#!/usr/bin/env python3
"""
Generate the SAR_LOGIC leaf cells (inv, tg, nand2, nor2) for gf180mcuD
variant=D -- Step 1 of the SAR-4 layout (see sar_logic/sar_designs/*.sch).

Sizes (from the verified schematics, all L=0.28u):
  inv   : PMOS 1u   / NMOS 0.5u
  tg    : PMOS 1u   / NMOS 0.5u   (post tg.sch W/L-swap fix)
  nand2 : PMOS 1u x2 parallel / NMOS 1u x2 series
  nor2  : PMOS 2u x2 series   / NMOS 0.5u x2 parallel

Style: planar cells in the spirit of gen_dac_switch_layout.build_nand2_cell
-- PDK PCell devices (validated geometry), POLY stripes for gate joins, and
M1-only interconnect. Keeping the leaves free of M2/M3 lets the DFF and
top-level assembly route channels on M2 (tracks) + M3 (drops) anywhere,
including directly over leaf cells, without layer conflicts.

Interconnect scheme per cell (all coordinates derived from PCell pad labels
at runtime, NOT hardcoded, so the same builder works across W values):
  - VDD rail above the PMOS row; VSS rail below the NMOS row.
  - One or two M1 "gap tracks" in the PMOS/NMOS inter-row gap carry the
    output and (for the 2-input gates) the series-mid or A/B terminal nets.
    Track spans and drop verticals are chosen so no vertical crosses a
    foreign track (same reasoning as the DAC nand2's y_top/y_bot/mid_y).
  - Gate joins ride POLY (crossing M1 tracks on a different layer); when
    the PMOS and NMOS gate-contact x differ (different W), the stripe jogs
    horizontally on POLY inside the gap.

Reuses gen_dac_switch_layout's environment fixes (HOME/USER + generic-PDK
activation), PCell params, label harvesting, and grid snapping verbatim.
"""

import sys

sys.path.insert(0, "/foss/designs/designs/scripts")

from gen_dac_switch_layout import (  # noqa: E402
    _add_label,
    _add_pcell,
    _fet_bbox,
    _fet_cell,
    _fet_params,
    _fet_place,
    _labels,
    _m1_wire,
    snap_to_grid,
)
import klayout.db as db  # noqa: E402

L_GATE = 0.28
ROW_GAP = 2.2   # PMOS-row-bbox to NMOS-row-bbox spacing: fits two 0.24um M1
                # tracks at 0.7um pitch with >=0.31um (M1.2a) clearance to the
                # row-edge pads (0.75um first-track offset), and exceeds the
                # 1.5um nwell-to-nmos-active margin proven by build_driver_cell
COL_GAP = 0.8   # inter-column bbox gap for the 2-input gates: two same-net
                # VDD-tied nwells 0.8um apart clear NW.2a_LV's 0.6um rule
TRACK0 = 0.75   # first gap track offset below the PMOS row bbox
TRACK_P = 0.7   # gap track pitch
RAIL_OFF = 0.5  # supply rail offset outside the row bbox
POLY_HW = 0.15  # poly stripe half-width (0.30um >= PL.1's 0.28um)


def _poly_wire(top, dbu, x0, y0, x1, y1, li_poly, hw=POLY_HW):
    def um(v):
        return int(round(v / dbu))
    top.shapes(li_poly).insert(
        db.Box(um(min(x0, x1) - hw), um(min(y0, y1) - hw), um(max(x0, x1) + hw), um(max(y0, y1) + hw))
    )


def _probe(kind, params):
    """Standalone-instantiate a PCell to measure its bbox in um."""
    probe_layout = db.Layout()
    probe_layout.dbu = 0.001
    probe_top = probe_layout.create_cell("probe")
    _add_pcell(probe_layout, probe_top, kind, params, db.Trans())
    probe_top.flatten(1)
    b = probe_top.bbox()
    d = probe_layout.dbu
    return (b.left * d, b.bottom * d, b.right * d, b.top * d)


def _gate_join(top, dbu, li_poly, pg, ng, jog_y):
    """POLY stripe joining a PMOS gate pad to the NMOS gate pad below it,
    jogging horizontally at jog_y (inside the row gap) if the two gate
    contacts sit at different x (different device widths shift the pad).

    The stripe spans exactly pad-center to pad-center: the PCell's own
    contact-pad poly (with its enclosure margin) already reaches the gate,
    and extending past the pad toward the device clips the active edge,
    producing 0.01um min-channel-width slivers (DF.2a_LV).

    Stripe half-width is 0.13 (0.26um), deliberately NARROWER than the
    0.28um gate poly: the NMOS gate pad sits on the far side of its row, so
    the descending stripe runs along the full channel at the gate x -- a
    stripe wider than the gate would widen the poly-over-active union and
    extract as a longer L (seen as L=0.3u with the 0.30um stripe). 0.26um
    stays inside the gate footprint (>=0.01um margin at 0.005 grid snap)
    and above the poly interconnect minimum width."""
    hw = 0.13
    if abs(pg[0] - ng[0]) < 0.01:
        _poly_wire(top, dbu, pg[0], ng[1], pg[0], pg[1], li_poly, hw=hw)
    else:
        _poly_wire(top, dbu, pg[0], jog_y, pg[0], pg[1], li_poly, hw=hw)
        _poly_wire(top, dbu, pg[0], jog_y, ng[0], jog_y, li_poly, hw=hw)
        _poly_wire(top, dbu, ng[0], ng[1], ng[0], jog_y, li_poly, hw=hw)


def _rails(top, dbu, li_m1, li_m1lbl, p_pads, n_pads, pmax, nmin, vdd="VDD", vss="VSS"):
    """VDD rail above the PMOS row / VSS rail below the NMOS row, with a
    vertical from every listed pad."""
    vdd_y = pmax + RAIL_OFF
    vss_y = nmin - RAIL_OFF
    xs = [p[0] for p in p_pads]
    _m1_wire(top, dbu, min(xs), vdd_y, max(xs), vdd_y, li_m1)
    for (x, y) in p_pads:
        _m1_wire(top, dbu, x, y, x, vdd_y, li_m1)
    _add_label(top, dbu, min(xs), vdd_y, vdd, li_m1lbl)
    xs = [p[0] for p in n_pads]
    _m1_wire(top, dbu, min(xs), vss_y, max(xs), vss_y, li_m1)
    for (x, y) in n_pads:
        _m1_wire(top, dbu, x, y, x, vss_y, li_m1)
    _add_label(top, dbu, min(xs), vss_y, vss, li_m1lbl)


def _track(top, dbu, li_m1, li_m1lbl, track_y, drops, label=None):
    """One horizontal M1 gap track plus a vertical drop from each pad."""
    xs = [p[0] for p in drops]
    _m1_wire(top, dbu, min(xs), track_y, max(xs), track_y, li_m1)
    for (x, y) in drops:
        _m1_wire(top, dbu, x, y, x, track_y, li_m1)
    if label:
        _add_label(top, dbu, min(xs), track_y, label, li_m1lbl)


def _dev(w, sd, g, sub, tap):
    """One device column spec for _place_rows. sd = [left_name, right_name]
    (physical sides); tap is _fet_cell's tap mode -- see the salicide note
    in gen_dac_switch_layout.py: a tap may only butt a diffusion that is on
    the tap's own supply."""
    return dict(w=w, sd=sd, g=g, sub=sub, tap=tap)


def _place_rows(layout, top, p_specs, n_specs):
    """Place PMOS columns (y=0) and NMOS columns (below, ROW_GAP clear).
    p_specs/n_specs: list of _dev() specs, one per column, left to right.

    Column k of both rows shares one origin x, so each PMOS gate sits
    directly above its NMOS gate and the POLY gate join is a straight
    stripe. The column pitch is whatever keeps COL_GAP between neighbouring
    device bboxes in BOTH rows (the bbox depends on the tap mode: a left
    tap extends the device to the left, a spaced tap to the right, no tap
    makes it narrower).

    A PMOS column with tap="none" has its nwell bridged to the PMOS column
    on its left, whose tap then ties both.

    Returns (pmax, pmin, nmax, nmin) row bbox y-extents in um."""
    dbu = layout.dbu
    li_nw = layout.layer(21, 0)
    assert len(p_specs) == len(n_specs)
    pdevs = [_fet_cell(layout, "pfet", d["w"], L_GATE, d["sd"], [d["g"]], d["sub"], d["tap"]) for d in p_specs]
    ndevs = [_fet_cell(layout, "nfet", d["w"], L_GATE, d["sd"], [d["g"]], d["sub"], d["tap"]) for d in n_specs]
    pbb = [_fet_bbox(c) for c in pdevs]
    nbb = [_fet_bbox(c) for c in ndevs]

    xs = [0.0]
    for k in range(1, len(pdevs)):
        pitch = max(bbs[k - 1][2] + COL_GAP - bbs[k][0] for bbs in (pbb, nbb))
        xs.append(xs[-1] + round(pitch / 0.005) * 0.005)

    pmin = min(bb[1] for bb in pbb)
    pmax = max(bb[3] for bb in pbb)
    nmin = nmax = None
    for k, x in enumerate(xs):
        _fet_place(top, pdevs[k], x, 0.0)
        y = pmin - ROW_GAP - nbb[k][3]
        _fet_place(top, ndevs[k], x, y)
        nmin = (y + nbb[k][1]) if nmin is None else min(nmin, y + nbb[k][1])
        nmax = (y + nbb[k][3]) if nmax is None else max(nmax, y + nbb[k][3])

    def um(v):
        return int(round(v / dbu))

    for k in range(1, len(pdevs)):
        if p_specs[k]["tap"] != "none":
            continue
        assert p_specs[k - 1]["tap"] != "none", "no tap to tie this nwell to"
        nwl = db.Region(pdevs[k - 1].begin_shapes_rec(li_nw)).bbox()
        nwr = db.Region(pdevs[k].begin_shapes_rec(li_nw)).bbox()
        top.shapes(li_nw).insert(db.Box(
            um(xs[k - 1]) + nwl.right - um(0.2), max(nwl.bottom, nwr.bottom),
            um(xs[k]) + nwr.left + um(0.2), min(nwl.top, nwr.top)))
    top.flatten(1)
    return pmax, pmin, nmax, nmin


def build_inv(layout, cell_name="inv", pfet_w=1.0, nfet_w=0.5):
    """inv.sch: XM1 vout vin VDD VDD pfet 1u; XM2 vout vin VSS VSS nfet 0.5u.

    Sources (VDD/VSS) are the left diffusions with the taps butted to them
    (tap="left"); the output drains on the right touch no tap."""
    top = layout.create_cell(cell_name)
    dbu = layout.dbu
    li_poly, li_m1, li_m1lbl = layout.layer(30, 0), layout.layer(34, 0), layout.layer(34, 10)
    pmax, pmin, nmax, nmin = _place_rows(
        layout, top,
        [_dev(pfet_w, ["ps", "pd"], "pg", "pvdd", "left")],
        [_dev(nfet_w, ["ns", "nd"], "ng", "ngnd", "left")])
    p, n = _labels(top, li_m1lbl, "p"), _labels(top, li_m1lbl, "n")

    _rails(top, dbu, li_m1, li_m1lbl, [p["ps"], p["pvdd"]], [n["ns"], n["ngnd"]], pmax, nmin)
    out_y = pmin - TRACK0
    _track(top, dbu, li_m1, li_m1lbl, out_y, [p["pd"], n["nd"]], "vout")
    _gate_join(top, dbu, li_poly, p["pg"], n["ng"], jog_y=pmin - TRACK0 - TRACK_P)
    _add_label(top, dbu, p["pg"][0], p["pg"][1], "vin", li_m1lbl)
    snap_to_grid(top)
    return top


def build_tg(layout, cell_name="tg", pfet_w=1.0, nfet_w=0.5):
    """tg.sch: XM1 A CTRL_B B VDD pfet 1u; XM2 A CTRL B VSS nfet 0.5u.
    Gates deliberately NOT joined (complementary clocks).

    Both terminals of both devices are signals, so no tap may touch either
    diffusion: tap="spaced" draws the nwell / substrate ties as separate
    diffusions clear of the devices."""
    top = layout.create_cell(cell_name)
    dbu = layout.dbu
    li_m1, li_m1lbl = layout.layer(34, 0), layout.layer(34, 10)
    pmax, pmin, nmax, nmin = _place_rows(
        layout, top,
        [_dev(pfet_w, ["ps", "pd"], "pg", "pvdd", "spaced")],
        [_dev(nfet_w, ["ns", "nd"], "ng", "ngnd", "spaced")])
    p, n = _labels(top, li_m1lbl, "p"), _labels(top, li_m1lbl, "n")

    # Only the well/substrate taps go to the rails (A/B are signal terminals).
    _rails(top, dbu, li_m1, li_m1lbl, [p["pvdd"]], [n["ngnd"]], pmax, nmin)
    a_y = pmin - TRACK0            # upper gap track: A = both drains
    b_y = a_y - TRACK_P            # lower gap track: B = both sources
    # a-track spans the drain-side (right) pads; b's source-side (left) pads
    # sit outside that span, so b's verticals never cross the a track.
    _track(top, dbu, li_m1, li_m1lbl, a_y, [p["pd"], n["nd"]], "A")
    _track(top, dbu, li_m1, li_m1lbl, b_y, [p["ps"], n["ns"]], "B")
    _add_label(top, dbu, p["pg"][0], p["pg"][1], "CTRL_B", li_m1lbl)
    _add_label(top, dbu, n["ng"][0], n["ng"][1], "CTRL", li_m1lbl)
    snap_to_grid(top)
    return top


def build_nand2(layout, cell_name="nand2", pfet_w=1.0, nfet_w=1.0):
    """nand2.sch: parallel PMOS (XM1/XM2, sources=VDD, drains=Z, gates A/B),
    series NMOS Z -[A]- net1 -[B]- VSS.

    Taps: both PMOS have VDD on the left diffusion -> tap="left". NMOS col
    B has VSS on its right diffusion -> tap="right". NMOS col A sits
    between Z and net1 with no supply terminal -> tap="none"; it shares the
    p-substrate that col B's tap ties."""
    top = layout.create_cell(cell_name)
    dbu = layout.dbu
    li_poly, li_m1, li_m1lbl = layout.layer(30, 0), layout.layer(34, 0), layout.layer(34, 10)
    pmax, pmin, nmax, nmin = _place_rows(
        layout, top,
        [_dev(pfet_w, ["ps_a", "pd_a"], "pg_a", "pvdd_a", "left"),
         _dev(pfet_w, ["ps_b", "pd_b"], "pg_b", "pvdd_b", "left")],
        [_dev(nfet_w, ["ns_a", "nd_a"], "ng_a", "", "none"),
         _dev(nfet_w, ["ns_b", "nd_b"], "ng_b", "ngnd_b", "right")])
    p, n = _labels(top, li_m1lbl, "p"), _labels(top, li_m1lbl, "n")

    _rails(
        top, dbu, li_m1, li_m1lbl,
        [p["ps_a"], p["pvdd_a"], p["ps_b"], p["pvdd_b"]],
        [n["nd_b"], n["ngnd_b"]],
        pmax, nmin,
    )
    # Series NMOS assignment: Z on col A's left diffusion (ns_a), mid on the
    # two inner diffusions (nd_a <-> ns_b), VSS on col B's right diffusion
    # (nd_b, wired in _rails above, with the substrate tap butted to it).
    z_y = pmin - TRACK0            # upper track: Z = pd_a + pd_b + ns_a
    mid_y = z_y - TRACK_P          # lower track: net1 = nd_a + ns_b
    # ns_a's vertical to z_y passes mid_y's height, but the mid track spans
    # only [nd_a.x, ns_b.x] and ns_a.x < nd_a.x -- no crossing. pd_a/pd_b's
    # drops to z_y stop above mid_y. (Same-reasoning as the DAC nand2 channel.)
    _track(top, dbu, li_m1, li_m1lbl, z_y, [p["pd_a"], p["pd_b"], n["ns_a"]], "Z")
    _track(top, dbu, li_m1, li_m1lbl, mid_y, [n["nd_a"], n["ns_b"]])
    jog = z_y - 2 * TRACK_P
    _gate_join(top, dbu, li_poly, p["pg_a"], n["ng_a"], jog_y=jog)
    _gate_join(top, dbu, li_poly, p["pg_b"], n["ng_b"], jog_y=jog)
    _add_label(top, dbu, p["pg_a"][0], p["pg_a"][1], "A", li_m1lbl)
    _add_label(top, dbu, p["pg_b"][0], p["pg_b"][1], "B", li_m1lbl)
    snap_to_grid(top)
    return top


def build_nor2(layout, cell_name="nor2", pfet_w=2.0, nfet_w=0.5):
    """nor2.sch: series PMOS VDD -[A]- net1 -[B]- Z (XM2 then XM1),
    parallel NMOS (XM3/XM4, drains=Z, sources=VSS, gates A/B).

    Taps: PMOS col A has VDD on its left diffusion -> tap="left". PMOS col
    B sits between net1 and Z with no supply terminal -> tap="none"; its
    nwell is bridged to col A's, whose tap ties both. Both NMOS have VSS on
    the left diffusion -> tap="left"."""
    top = layout.create_cell(cell_name)
    dbu = layout.dbu
    li_poly, li_m1, li_m1lbl = layout.layer(30, 0), layout.layer(34, 0), layout.layer(34, 10)
    pmax, pmin, nmax, nmin = _place_rows(
        layout, top,
        [_dev(pfet_w, ["ps_a", "pd_a"], "pg_a", "pvdd_a", "left"),
         _dev(pfet_w, ["ps_b", "pd_b"], "pg_b", "", "none")],
        [_dev(nfet_w, ["ns_a", "nd_a"], "ng_a", "ngnd_a", "left"),
         _dev(nfet_w, ["ns_b", "nd_b"], "ng_b", "ngnd_b", "left")])
    p, n = _labels(top, li_m1lbl, "p"), _labels(top, li_m1lbl, "n")

    _rails(
        top, dbu, li_m1, li_m1lbl,
        [p["ps_a"], p["pvdd_a"]],
        [n["ns_a"], n["ngnd_a"], n["ns_b"], n["ngnd_b"]],
        pmax, nmin,
    )
    # net1 (series mid): the adjacent inner PMOS diffusions, narrow upper
    # track. Z: col B's outer PMOS drain + both NMOS drains, lower track --
    # pd_b's drop passes net1_y's height but net1's span [pd_a.x, ps_b.x]
    # ends left of pd_b.x; the NMOS drain drops stop below net1_y.
    net1_y = pmin - TRACK0
    z_y = net1_y - TRACK_P
    _track(top, dbu, li_m1, li_m1lbl, net1_y, [p["pd_a"], p["ps_b"]])
    _track(top, dbu, li_m1, li_m1lbl, z_y, [p["pd_b"], n["nd_a"], n["nd_b"]], "Z")
    jog = z_y - TRACK_P
    _gate_join(top, dbu, li_poly, p["pg_a"], n["ng_a"], jog_y=jog)
    _gate_join(top, dbu, li_poly, p["pg_b"], n["ng_b"], jog_y=jog)
    _add_label(top, dbu, p["pg_a"][0], p["pg_a"][1], "A", li_m1lbl)
    _add_label(top, dbu, p["pg_b"][0], p["pg_b"][1], "B", li_m1lbl)
    snap_to_grid(top)
    return top


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--fold", type=int, default=0,
                    help="fold the top row into N stacked rows (0 = flat, the "
                         "signed-off SAR-4 strip); folded output goes to --out")
    ap.add_argument("--out", default=None,
                    help="output GDS path (default: sar_cells.gds flat, "
                         "sar_folded.gds folded)")
    args = ap.parse_args()

    layout = db.Layout()
    layout.dbu = 0.001
    cells = {
        "inv": build_inv(layout),
        "tg": build_tg(layout),
        "nand2": build_nand2(layout),
        "nor2": build_nor2(layout),
    }
    cells["dff_set_n"] = build_dff(layout, cells, "set")
    cells["dff_rst_n"] = build_dff(layout, cells, "rst")
    if args.fold:
        top = build_sar_top_folded(layout, cells, n_rows=args.fold)
        out = args.out or "/foss/designs/sar_logic/layout/sar_folded.gds"
    else:
        top = build_sar_top(layout, cells)
        out = args.out or "/foss/designs/sar_logic/layout/sar_cells.gds"
    b = top.bbox()
    options = db.SaveLayoutOptions()
    options.write_context_info = False
    layout.write(out, options)
    print("wrote %s topcell=%s size=%.2f x %.2f um" % (
        out, top.name, b.width() * layout.dbu, b.height() * layout.dbu))




# ======================================================================
# Step 2: DFF assembly -- leaf cells in a row + M2-track/M3-drop channel
# ======================================================================

from gen_dac_switch_layout import (  # noqa: E402
    _m2_wire,
    _m3_wire,
    _m4_wire,
    _via2_hop,
    _via3_hop,
    _via_transition,
)

PIN_NAMES = {
    "inv": ("VDD", "VSS", "vin", "vout"),
    "tg": ("VDD", "VSS", "A", "B", "CTRL", "CTRL_B"),
    "nand2": ("VDD", "VSS", "A", "B", "Z"),
    "nor2": ("VDD", "VSS", "A", "B", "Z"),
}
CELL_GAP = 1.2    # leaf-bbox gap in the row (also > NW.2a's 0.6um same-potential nwell rule)
TRACK_PITCH = 0.65  # M2 track pitch: 0.195 (landing-pad hw) + 0.16 (wire hw)
                    # + 0.28 (M2.2a) = 0.635 -- a drop's track-landing pad
                    # must clear the NEIGHBORING track's wire, not just
                    # wire-to-wire (which 0.6 would satisfy)
DROP_PITCH = 0.8   # min x pitch between M3 drop verticals

# Pins that sit on a leaf device's native gate-contact pad. The native pad is
# only ~0.26um wide with S/D contact-column M1 ~0.44um away on BOTH sides, so
# the standard 0.46um _via_transition landing violates M1.2a (0.31um) there.
# V1.3a needs zero M1 overlap of via1, and V1.3c's end-of-line overlap only
# applies along the narrow direction's ends -- so a 0.26um-wide by 0.60um-tall
# landing (matching the native pad width, extending along the gate) is legal
# on both counts while keeping exactly 0.31um to the neighbors.
GATE_PINS = {
    ("inv", "vin"), ("tg", "CTRL"), ("tg", "CTRL_B"),
    ("nand2", "A"), ("nand2", "B"), ("nor2", "A"), ("nor2", "B"),
}


def _cell_pins(cell, names):
    """Pin-label positions (um) of `cell`, filtered to `names`."""
    layout = cell.layout()
    li = layout.layer(34, 10)
    dbu = layout.dbu
    out = {}
    for shp in cell.shapes(li).each():
        if shp.is_text() and shp.text.string in names:
            out[shp.text.string] = (shp.text.x * dbu, shp.text.y * dbu)
    return out


def _place_row(layout, top, cells, insts):
    """Place leaf instances left-to-right, bbox tops aligned at y=0.
    insts: list of (inst_name, cell_name, {leaf_pin: net}).
    Returns (pin_list, row_right): pin_list = [(net, x, y), ...]."""
    dbu = layout.dbu
    x_cursor = 0.0
    pin_list = []
    supply_pins = {}
    for _iname, cname, pinmap in insts:
        cell = cells[cname]
        bb = cell.bbox()
        x_off = x_cursor - bb.left * dbu
        y_off = -bb.top * dbu
        top.insert(db.CellInstArray(
            cell.cell_index(),
            db.Trans(db.Vector(int(round(x_off / dbu)), int(round(y_off / dbu)))),
        ))
        pins = _cell_pins(cell, PIN_NAMES[cname])
        for leaf_pin, net in pinmap.items():
            px, py = pins[leaf_pin]
            if net in ("VDD", "VSS"):
                # supplies ride M1 straps, not channel tracks (congestion +
                # power integrity) -- see build_dff
                supply_pins.setdefault(net, []).append((px + x_off, py + y_off))
                continue
            kind = "gate" if (cname, leaf_pin) in GATE_PINS else "pad"
            pin_list.append((net, px + x_off, py + y_off, kind))
        x_cursor += bb.width() * dbu + CELL_GAP
    return pin_list, supply_pins, x_cursor - CELL_GAP


def channel_route(layout, top, pin_list, exports, y_ch0, stagger=0.0):
    """Connect every pin of each net through one M2 track per net in the
    channel above the row (y >= y_ch0), reaching pins with M3 verticals.

    Constraint model (why this is correct by construction): leaf cells are
    poly+M1 only, so M2/M3 may run anywhere over them. The only conflicts
    possible are M2-track vs M2-track (avoided: one exclusive track y per
    net) and M3-drop vs M3-drop (avoided: >= DROP_PITCH x spacing via the
    greedy assignment below). M3 verticals crossing foreign M2 tracks are
    different layers. Each drop is: pin M1 pad -> via1/M2 -> short same-y
    M2 jog to its assigned drop x -> via2/M3 -> vertical to its net's
    track y -> via2/M2 landing merged with the track.

    exports: [(net, port_name), ...] -> M3 stubs from the net track up to
    a pad row at the channel top, labeled for the next hierarchy level.

    stagger > 0 arranges the export pads as a REVERSE staircase (leftmost
    pad highest, each next pad `stagger` lower) instead of one shared
    y_top row. Purpose: a later hierarchy level can leave each pad with a
    horizontal M3 feeder running RIGHT at the pad's own y -- the feeder
    then only crosses the M3 verticals of pads further right, whose tops
    are strictly LOWER, so no same-layer conflict is possible by
    construction (the fold-level analogue of the one-track-per-net rule).
    stagger must be >= 0.195 + 0.16 + 0.30 = 0.655 (pad hw + wire hw +
    M3 spacing) -- use 0.7.

    Returns (y_top, next free x after the exports, export pad list
    [(net, port, x, y), ...])."""
    dbu = layout.dbu
    li_m1 = layout.layer(34, 0)
    li_m1lbl = layout.layer(34, 10)
    li_v1 = layout.layer(35, 0)
    li_m2 = layout.layer(36, 0)
    li_v2 = layout.layer(38, 0)
    li_m3 = layout.layer(42, 0)

    def um(v):
        return int(round(v / dbu))

    def m2_pad(x, y, hw=0.195):
        top.shapes(li_m2).insert(db.Box(um(x - hw), um(y - hw), um(x + hw), um(y + hw)))

    nets = []
    for net, _x, _y, _k in pin_list:
        if net not in nets:
            nets.append(net)
    track_y = {net: y_ch0 + i * TRACK_PITCH for i, net in enumerate(nets)}
    y_top = y_ch0 + len(nets) * TRACK_PITCH + 0.6

    # greedy left-to-right drop-x assignment at >= DROP_PITCH. Pins of kind
    # "m3" (fixed export pads from a sub-block) are immovable: flexible pins
    # must clear them, hopping past when squeezed (the resulting longer M2
    # jog only crosses M3 pads/verticals -- different layers -- because the
    # export pads sit in a y band no flexible pin shares).
    order = sorted(range(len(pin_list)), key=lambda i: (pin_list[i][1], pin_list[i][2]))
    reserved = sorted(pin_list[i][1] for i in order if pin_list[i][3] == "m3")
    drop_x = {}
    cursor = None
    for i in order:
        _net, x, _y, kind = pin_list[i]
        if kind == "m3":
            drop_x[i] = x
            cursor = x if cursor is None else max(cursor, x)
            continue
        dx = x if cursor is None else max(x, cursor + DROP_PITCH)
        for r in reserved:
            if abs(dx - r) < DROP_PITCH:
                dx = r + DROP_PITCH
        drop_x[i] = dx
        cursor = dx

    span = {net: [None, None] for net in nets}
    for i, (net, px, py, kind) in enumerate(pin_list):
        dx = drop_x[i]
        if kind == "m3":
            # drop starts on an existing M3 export pad -- no via1, no jog
            ty = track_y[net]
            _m3_wire(top, dbu, px, py, px, ty, li_m3)
            m2_pad(px, ty)
            _via2_hop(top, dbu, px, ty, li_v2, li_m3)
            s = span[net]
            s[0] = px if s[0] is None else min(s[0], px)
            s[1] = px if s[1] is None else max(s[1], px)
            continue
        if kind == "gate":
            # skinny-tall M1 landing on the native gate pad (see GATE_PINS)
            top.shapes(li_m1).insert(db.Box(um(px - 0.13), um(py - 0.30), um(px + 0.13), um(py + 0.30)))
            top.shapes(li_v1).insert(db.Box(um(px - 0.13), um(py - 0.13), um(px + 0.13), um(py + 0.13)))
            m2_pad(px, py)
        else:
            _via_transition(top, dbu, px, py, li_m1, li_v1, li_m2)
        if abs(dx - px) > 0.005:
            # The jog joins two 0.39um pads with a 0.32um wire. When the
            # pads are closer than M2.2a's 0.28um but not overlapping (jog
            # length 0.39..0.67um) the 0.035um steps above and below the
            # wire face each other across a sub-minimum notch -- draw such a
            # short jog pad-high so the two pads and the jog are one bar.
            short = abs(dx - px) < 0.39 + 0.28 + 0.01
            _m2_wire(top, dbu, px, py, dx, py, li_m2, hw=0.195 if short else 0.16)
            m2_pad(dx, py)  # V2.3c/d: via2 needs a full pad, not the 0.32um wire end
        _via2_hop(top, dbu, dx, py, li_v2, li_m3)
        ty = track_y[net]
        _m3_wire(top, dbu, dx, py, dx, ty, li_m3)
        m2_pad(dx, ty)      # V2.3c/d: landing pad where the vertical meets the track
        _via2_hop(top, dbu, dx, ty, li_v2, li_m3)
        s = span[net]
        s[0] = dx if s[0] is None else min(s[0], dx)
        s[1] = dx if s[1] is None else max(s[1], dx)

    # export stubs get their own x slots right of all drops
    ex_x0 = (max(d for d in drop_x.values()) if drop_x else 0.0) + 1.0
    pads = []
    n_ex = len(exports)
    for k, (net, port) in enumerate(exports):
        ex = ex_x0 + k * DROP_PITCH
        pad_y = y_top + (n_ex - 1 - k) * stagger
        ty = track_y[net]
        m2_pad(ex, ty)
        _via2_hop(top, dbu, ex, ty, li_v2, li_m3)
        _m3_wire(top, dbu, ex, ty, ex, pad_y, li_m3)
        top.shapes(li_m3).insert(db.Box(
            int(round((ex - 0.195) / dbu)), int(round((pad_y - 0.195) / dbu)),
            int(round((ex + 0.195) / dbu)), int(round((pad_y + 0.195) / dbu)),
        ))
        _add_label(top, dbu, ex, pad_y, port, li_m1lbl)
        pads.append((net, port, ex, pad_y))
        s = span[net]
        s[0] = ex if s[0] is None else min(s[0], ex)
        s[1] = ex if s[1] is None else max(s[1], ex)

    for net in nets:
        s = span[net]
        ty = track_y[net]
        _m2_wire(top, dbu, s[0], ty, s[1], ty, li_m2)
        # via2/M2 landings along the track already exist at each drop x
    return y_top, ex_x0 + len(exports) * DROP_PITCH, pads


DFF_SET_INSTS = [
    ("x10", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "CLK", "vout": "net7"}),
    ("x11", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "RST_N", "vout": "net8"}),
    ("x2", "tg", {"VDD": "VDD", "VSS": "VSS", "CTRL": "net7", "CTRL_B": "CLK", "A": "D", "B": "net3"}),
    ("x5", "nor2", {"VDD": "VDD", "VSS": "VSS", "A": "net3", "B": "net8", "Z": "net1"}),
    ("x7", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net1", "vout": "net2"}),
    ("x1", "tg", {"VDD": "VDD", "VSS": "VSS", "CTRL": "CLK", "CTRL_B": "net7", "A": "net2", "B": "net3"}),
    ("x3", "tg", {"VDD": "VDD", "VSS": "VSS", "CTRL": "CLK", "CTRL_B": "net7", "A": "net2", "B": "net6"}),
    ("x6", "nor2", {"VDD": "VDD", "VSS": "VSS", "A": "net6", "B": "net8", "Z": "net4"}),
    ("x9", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net4", "vout": "net5"}),
    ("x4", "tg", {"VDD": "VDD", "VSS": "VSS", "CTRL": "net7", "CTRL_B": "CLK", "A": "net5", "B": "net6"}),
    ("x8", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net4", "vout": "Q"}),
]

DFF_RST_INSTS = [
    ("x10", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "CLK", "vout": "net7"}),
    ("x2", "tg", {"VDD": "VDD", "VSS": "VSS", "CTRL": "net7", "CTRL_B": "CLK", "A": "D", "B": "net1"}),
    ("x5", "nand2", {"VDD": "VDD", "VSS": "VSS", "A": "net1", "B": "RST_N", "Z": "net3"}),
    ("x7", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net3", "vout": "net4"}),
    ("x1", "tg", {"VDD": "VDD", "VSS": "VSS", "CTRL": "CLK", "CTRL_B": "net7", "A": "net4", "B": "net1"}),
    ("x3", "tg", {"VDD": "VDD", "VSS": "VSS", "CTRL": "CLK", "CTRL_B": "net7", "A": "net4", "B": "net2"}),
    ("x6", "nand2", {"VDD": "VDD", "VSS": "VSS", "A": "net2", "B": "RST_N", "Z": "net5"}),
    ("x9", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net5", "vout": "net6"}),
    ("x4", "tg", {"VDD": "VDD", "VSS": "VSS", "CTRL": "net7", "CTRL_B": "CLK", "A": "net6", "B": "net2"}),
    ("x8", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net5", "vout": "Q"}),
]

DFF_PORTS = [("CLK", "CLK"), ("D", "D"), ("Q", "Q"), ("RST_N", "RST_N")]


def _supply_straps(layout, top, supply_pins, y_top, ex_x0):
    """M1 supply straps + M3 export stubs. All leaf cells are top-aligned,
    so every VDD rail label sits at the same y -- one strap through them
    merges the rails. VSS rails differ in depth per cell type (different
    device widths), so each gets a stub down to a common bottom strap.
    Returns nothing; exports land at the strap's right end."""
    dbu = layout.dbu
    li_m1 = layout.layer(34, 0)
    li_m1lbl = layout.layer(34, 10)
    li_v1 = layout.layer(35, 0)
    li_m2 = layout.layer(36, 0)
    li_v2 = layout.layer(38, 0)
    li_m3 = layout.layer(42, 0)

    def um(v):
        return int(round(v / dbu))

    vdd = supply_pins["VDD"]
    vss = supply_pins["VSS"]
    vdd_y = vdd[0][1]
    vss_y = min(y for _x, y in vss) - 0.6
    ex_vdd = max(ex_x0, max(x for x, _y in vdd + vss) + 2.0)
    ex_vss = ex_vdd + DROP_PITCH
    _m1_wire(top, dbu, min(x for x, _y in vdd), vdd_y, ex_vdd, vdd_y, li_m1)
    for x, y in vss:
        _m1_wire(top, dbu, x, y, x, vss_y, li_m1)
    _m1_wire(top, dbu, min(x for x, _y in vss), vss_y, ex_vss, vss_y, li_m1)
    for port, sx, sy in (("VDD", ex_vdd, vdd_y), ("VSS", ex_vss, vss_y)):
        _via_transition(top, dbu, sx, sy, li_m1, li_v1, li_m2)
        _via2_hop(top, dbu, sx, sy, li_v2, li_m3)
        _m3_wire(top, dbu, sx, sy, sx, y_top, li_m3)
        top.shapes(li_m3).insert(db.Box(
            um(sx - 0.195), um(y_top - 0.195), um(sx + 0.195), um(y_top + 0.195)))
        _add_label(top, dbu, sx, y_top, port, li_m1lbl)


def build_dff(layout, cells, variant):
    name = "dff_set_n" if variant == "set" else "dff_rst_n"
    insts = DFF_SET_INSTS if variant == "set" else DFF_RST_INSTS
    top = layout.create_cell(name)
    pin_list, supply_pins, _right = _place_row(layout, top, cells, insts)
    y_top, ex_next, _pads = channel_route(layout, top, pin_list, DFF_PORTS, y_ch0=1.0)
    _supply_straps(layout, top, supply_pins, y_top, ex_next)
    snap_to_grid(top)
    return top




# ======================================================================
# Step 3: sar_logic top level -- 17 DFFs + 8x(nor2+inv) in one row
# ======================================================================
# Same channel scheme one level up. DFF pins are M3 export pads at the
# cell top edge (kind "m3": fixed x, no via1/jog -- the drop starts on
# M3 directly). nor2/inv leaves stay poly+M1-only, so their pins accept
# ordinary drops even under the top channel. Supplies are plain channel
# nets here: ~67 supply pins spread over a ~1.2mm row have none of the
# congestion that motivated the DFF-level M1 straps.

DFF_PIN_NAMES = ("VDD", "CLK", "D", "Q", "RST_N", "VSS")

SAR_TOP_INSTS = [
    # 9-FF one-hot sequencer (S7 seeds via async set; D of S7 tied to VSS)
    ("XS7", "dff_set_n", {"VDD": "VDD", "CLK": "CLK", "D": "VSS", "Q": "net1", "RST_N": "RST_N", "VSS": "VSS"}),
    ("XS6", "dff_rst_n", {"VDD": "VDD", "CLK": "CLK", "D": "net1", "Q": "net8", "RST_N": "RST_N", "VSS": "VSS"}),
    ("XS5", "dff_rst_n", {"VDD": "VDD", "CLK": "CLK", "D": "net8", "Q": "net2", "RST_N": "RST_N", "VSS": "VSS"}),
    ("XS4", "dff_rst_n", {"VDD": "VDD", "CLK": "CLK", "D": "net2", "Q": "net3", "RST_N": "RST_N", "VSS": "VSS"}),
    ("XS3", "dff_rst_n", {"VDD": "VDD", "CLK": "CLK", "D": "net3", "Q": "net4", "RST_N": "RST_N", "VSS": "VSS"}),
    ("XS2", "dff_rst_n", {"VDD": "VDD", "CLK": "CLK", "D": "net4", "Q": "net7", "RST_N": "RST_N", "VSS": "VSS"}),
    ("XS1", "dff_rst_n", {"VDD": "VDD", "CLK": "CLK", "D": "net7", "Q": "net5", "RST_N": "RST_N", "VSS": "VSS"}),
    ("XS0", "dff_rst_n", {"VDD": "VDD", "CLK": "CLK", "D": "net5", "Q": "net6", "RST_N": "RST_N", "VSS": "VSS"}),
    ("XSEOC", "dff_rst_n", {"VDD": "VDD", "CLK": "CLK", "D": "net6", "Q": "EOC", "RST_N": "RST_N", "VSS": "VSS"}),
    # per-bit slices: code FF (clocked by the next sequencer tap) + OR stage
    ("XC7", "dff_rst_n", {"VDD": "VDD", "CLK": "net8", "D": "CMP_OUT", "Q": "net9", "RST_N": "RST_N", "VSS": "VSS"}),
    ("x1", "nor2", {"VDD": "VDD", "VSS": "VSS", "A": "net9", "B": "net1", "Z": "net17"}),
    ("x2", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net17", "vout": "BIT_7"}),
    ("XC6", "dff_rst_n", {"VDD": "VDD", "CLK": "net2", "D": "CMP_OUT", "Q": "net10", "RST_N": "RST_N", "VSS": "VSS"}),
    ("x3", "nor2", {"VDD": "VDD", "VSS": "VSS", "A": "net10", "B": "net8", "Z": "net18"}),
    ("x4", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net18", "vout": "BIT_6"}),
    ("XC5", "dff_rst_n", {"VDD": "VDD", "CLK": "net3", "D": "CMP_OUT", "Q": "net11", "RST_N": "RST_N", "VSS": "VSS"}),
    ("x5", "nor2", {"VDD": "VDD", "VSS": "VSS", "A": "net11", "B": "net2", "Z": "net19"}),
    ("x6", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net19", "vout": "BIT_5"}),
    ("XC4", "dff_rst_n", {"VDD": "VDD", "CLK": "net4", "D": "CMP_OUT", "Q": "net12", "RST_N": "RST_N", "VSS": "VSS"}),
    ("x7", "nor2", {"VDD": "VDD", "VSS": "VSS", "A": "net12", "B": "net3", "Z": "net20"}),
    ("x8", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net20", "vout": "BIT_4"}),
    ("XC3", "dff_rst_n", {"VDD": "VDD", "CLK": "net7", "D": "CMP_OUT", "Q": "net13", "RST_N": "RST_N", "VSS": "VSS"}),
    ("x9", "nor2", {"VDD": "VDD", "VSS": "VSS", "A": "net13", "B": "net4", "Z": "net21"}),
    ("x10", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net21", "vout": "BIT_3"}),
    ("XC2", "dff_rst_n", {"VDD": "VDD", "CLK": "net5", "D": "CMP_OUT", "Q": "net14", "RST_N": "RST_N", "VSS": "VSS"}),
    ("x11", "nor2", {"VDD": "VDD", "VSS": "VSS", "A": "net14", "B": "net7", "Z": "net22"}),
    ("x12", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net22", "vout": "BIT_2"}),
    ("XC1", "dff_rst_n", {"VDD": "VDD", "CLK": "net6", "D": "CMP_OUT", "Q": "net15", "RST_N": "RST_N", "VSS": "VSS"}),
    ("x13", "nor2", {"VDD": "VDD", "VSS": "VSS", "A": "net15", "B": "net5", "Z": "net23"}),
    ("x14", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net23", "vout": "BIT_1"}),
    ("XC0", "dff_rst_n", {"VDD": "VDD", "CLK": "EOC", "D": "CMP_OUT", "Q": "net16", "RST_N": "RST_N", "VSS": "VSS"}),
    ("x15", "nor2", {"VDD": "VDD", "VSS": "VSS", "A": "net16", "B": "net6", "Z": "net24"}),
    ("x16", "inv", {"VDD": "VDD", "VSS": "VSS", "vin": "net24", "vout": "BIT_0"}),
]

SAR_TOP_PORTS = [
    ("VDD", "VDD"), ("VSS", "VSS"),
    ("BIT_7", "BIT_7"), ("BIT_6", "BIT_6"), ("BIT_5", "BIT_5"), ("BIT_4", "BIT_4"),
    ("BIT_3", "BIT_3"), ("BIT_2", "BIT_2"), ("BIT_1", "BIT_1"), ("BIT_0", "BIT_0"),
    ("EOC", "EOC"), ("RST_N", "RST_N"), ("CMP_OUT", "CMP_OUT"), ("CLK", "CLK"),
]

TOP_CELL_GAP = 2.5  # extra clearance so leaf-pin M2 jogs pushed rightward
                    # cannot reach into a neighboring DFF's internal M2/M3


def _place_top_insts(layout, top, cells, insts):
    """Place top-row instances left-to-right (bbox tops at y=0) and return
    their pin_list for channel_route -- the shared placement engine for the
    flat sar_logic row and each row of the folded variant."""
    dbu = layout.dbu
    x_cursor = 0.0
    pin_list = []
    for _iname, cname, pinmap in insts:
        cell = cells[cname]
        bb = cell.bbox()
        x_off = x_cursor - bb.left * dbu
        y_off = -bb.top * dbu
        top.insert(db.CellInstArray(
            cell.cell_index(),
            db.Trans(db.Vector(int(round(x_off / dbu)), int(round(y_off / dbu)))),
        ))
        if cname.startswith("dff"):
            pins = _cell_pins(cell, DFF_PIN_NAMES)
            kinds = {p: "m3" for p in DFF_PIN_NAMES}
        else:
            pins = _cell_pins(cell, PIN_NAMES[cname])
            kinds = {p: ("gate" if (cname, p) in GATE_PINS else "pad") for p in PIN_NAMES[cname]}
        for leaf_pin, net in pinmap.items():
            px, py = pins[leaf_pin]
            pin_list.append((net, px + x_off, py + y_off, kinds[leaf_pin]))
        x_cursor += bb.width() * dbu + TOP_CELL_GAP
    return pin_list


def build_sar_top(layout, cells):
    top = layout.create_cell("sar_logic")
    pin_list = _place_top_insts(layout, top, cells, SAR_TOP_INSTS)
    channel_route(layout, top, pin_list, SAR_TOP_PORTS, y_ch0=1.2)
    snap_to_grid(top)
    return top




# ======================================================================
# Step 4 (INT-8): folded sar_logic -- same instances, N stacked rows
# ======================================================================
# The flat 1219.6 x 45.7 um strip does not fit padring slot B (558.75 um
# usable width), so the same SAR_TOP_INSTS are split into width-balanced
# rows (breaking only at slice starts, i.e. before an XS*/XC* DFF, so all
# nor2/inv slice-local nets stay in-row) and stacked vertically.
#
# Fold-level routing model (correct by construction, mirroring
# channel_route's argument): every net that spans rows -- or is a
# top-level port -- gets ONE exclusive vertical M4 track in a channel
# right of all rows. Each row exports its channel nets as reverse-
# staircase M3 pads (channel_route stagger=0.7): pad k of a row sits at
# its own y, so its horizontal M3 feeder to the M4 track crosses only
# the M3 verticals of pads further right, which top out strictly lower
# -- no same-layer crossing. Feeders vs. foreign M4 verticals and M4
# verticals vs. anything in the rows are different-layer by definition
# (rows are poly..M3 only). Ports are labeled on their M4 track pad
# (46/10), the pattern LVS-proven by the DAC's DAC_TOP label.

FOLD_ROW_GAP = 3.0   # bbox gap between stacked rows: metal-only export pads
                     # of row k+1 face DFF nwell/active bottoms of row k --
                     # no same-layer pairing closer than intra-row precedent
FOLD_CH_GAP = 2.0    # rows' right edge to first M4 track
FOLD_M4_PITCH = 0.8  # exclusive M4 vertical track pitch (= DROP_PITCH)


def _partition_slices(cells, n_rows):
    """Split SAR_TOP_INSTS into n_rows width-balanced runs, breaking only
    before a DFF instance (slice starts) so slice-internal nets never
    cross rows."""
    dbu = 0.001
    widths = [cells[c].bbox().width() * dbu + TOP_CELL_GAP for _, c, _ in SAR_TOP_INSTS]
    total = sum(widths)
    target = total / n_rows
    rows, cur, acc = [], [], 0.0
    for inst, w in zip(SAR_TOP_INSTS, widths):
        breakable = inst[1].startswith("dff")
        if cur and breakable and acc + w / 2 > target and len(rows) < n_rows - 1:
            rows.append(cur)
            cur, acc = [], 0.0
        cur.append(inst)
        acc += w
    rows.append(cur)
    return rows


def build_sar_top_folded(layout, cells, n_rows=3):
    dbu = layout.dbu
    li_m3 = layout.layer(42, 0)
    li_v3 = layout.layer(40, 0)
    li_m4 = layout.layer(46, 0)
    li_m4lbl = layout.layer(46, 10)

    def um(v):
        return int(round(v / dbu))

    rows = _partition_slices(cells, n_rows)
    nets_by_row = [set(n for _, _, pm in row for n in pm.values()) for row in rows]
    port_nets = [net for net, _port in SAR_TOP_PORTS]
    crossing = set()
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            crossing |= nets_by_row[i] & nets_by_row[j]
    channel_nets = sorted(crossing | set(port_nets),
                          key=lambda n: (port_nets.index(n) if n in port_nets else 99, n))

    top = layout.create_cell("sar_logic")
    pads_all = []
    y_cursor = 0.0
    x_right = 0.0
    for k, row in enumerate(rows):
        rc = layout.create_cell("sar_fold_row%d" % k)
        pin_list = _place_top_insts(layout, rc, cells, row)
        present = [n for n in channel_nets if any(p[0] == n for p in pin_list)]
        present.sort(key=lambda n: min(p[1] for p in pin_list if p[0] == n))
        _yt, _xe, pads = channel_route(layout, rc, pin_list,
                                       [(n, n) for n in present], y_ch0=1.2, stagger=0.7)
        snap_to_grid(rc)
        bb = rc.bbox()
        x_off = -bb.left * dbu
        y_off = y_cursor - bb.top * dbu
        top.insert(db.CellInstArray(
            rc.cell_index(), db.Trans(db.Vector(um(x_off), um(y_off)))))
        pads_all += [(net, x + x_off, y + y_off) for net, _p, x, y in pads]
        x_right = max(x_right, x_off + bb.right * dbu)
        y_cursor -= bb.height() * dbu + FOLD_ROW_GAP

    x_ch0 = x_right + FOLD_CH_GAP
    slot_x = {net: x_ch0 + i * FOLD_M4_PITCH for i, net in enumerate(channel_nets)}
    for net in channel_nets:
        pts = [(x, y) for n, x, y in pads_all if n == net]
        sx = slot_x[net]
        for (px, py) in pts:
            _m3_wire(top, dbu, px, py, sx, py, li_m3)
            # full M3 landing pad under the via3 (0.39um, same enclosure
            # rationale as the channel router's V2.3c/d m2_pad landings)
            top.shapes(li_m3).insert(db.Box(
                um(sx - 0.195), um(py - 0.195), um(sx + 0.195), um(py + 0.195)))
            _via3_hop(top, dbu, sx, py, li_v3, li_m4)
        ys = [py for _px, py in pts]
        _m4_wire(top, dbu, sx, min(ys), sx, max(ys), li_m4)
        if net in port_nets:
            _add_label(top, dbu, sx, max(ys), net, li_m4lbl)
    snap_to_grid(top)
    return top


if __name__ == "__main__":
    main()
