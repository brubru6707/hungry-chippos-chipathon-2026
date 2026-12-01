#!/usr/bin/env python3
"""
Butted-tap (salicide) short checker for gf180mcu layouts.

Why: gf180mcu diffusion is salicided, so an n+ diffusion that touches a p+
diffusion inside one COMP island is a metallic short between them. A well /
substrate tap butted against a transistor source/drain therefore ties that
terminal to the tap's supply. That is fine when the terminal is the same
supply (a rail-tied source) and fatal otherwise (an output, a transfer-gate
terminal, a series-stack mid node). The PDK DRC and LVS decks do not model
this, so both stay clean on a layout that is shorted on silicon.

What it does: flattens the top cell, extracts plain geometric connectivity
with implant-split diffusion (the same view LVS has), then looks at every
place an n+ diffusion piece touches a p+ diffusion piece and requires both
pieces to be on the same net. A tap piece with no contact of its own is its
own net and takes the neighbour's potential through the salicide; that is
only legal if every tap of the same well / the substrate ends up on one net,
which the "salicide view" pass checks by re-extracting with the diffusion
merged across implants and requiring that no two labelled nets merge.

Usage (inside the iic-osic-tools container):
  python3 check_butted_taps.py <layout.gds> [topcell]
Exit code 0 = clean, 1 = violations.
"""

import sys

import klayout.db as db

# gf180mcu layer map (layer, datatype)
COMP, NWELL, DNWELL, LVPWELL = (22, 0), (21, 0), (12, 0), (204, 0)
POLY, NPLUS, PPLUS, CONT = (30, 0), (32, 0), (31, 0), (33, 0)
SAB = (49, 0)
MIM = (75, 0)   # CAP_MIM top plate (mim_option B sits between Metal4 and MetalTop)
METALS = [(34, 0), (36, 0), (42, 0), (46, 0), (81, 0)]
VIAS = [(35, 0), (38, 0), (40, 0), (41, 0)]
LABELS = [(34, 10), (36, 10), (42, 10), (46, 10), (81, 10)]
SUPPLY_HINT = ("VDD", "VSS", "DVDD", "DVSS", "GND", "AVDD", "AVSS")


def _region(l2n_or_none, layout, top, ld):
    li = layout.find_layer(*ld)
    if li is None:
        return db.Region()
    return db.Region(top.begin_shapes_rec(li))


def _extract(layout, top, merge_implants):
    """Return (l2n, layers dict). merge_implants=True is the salicide view."""
    l2n = db.LayoutToNetlist(db.RecursiveShapeIterator(layout, top, []))

    def mk(ld, name):
        li = layout.find_layer(*ld)
        if li is None:
            return l2n.make_layer(name)
        return l2n.make_layer(li, name)

    comp = mk(COMP, "comp")
    nwell = mk(NWELL, "nwell")
    dnwell = mk(DNWELL, "dnwell")
    poly = mk(POLY, "poly")
    nplus = mk(NPLUS, "nplus")
    pplus = mk(PPLUS, "pplus")
    cont = mk(CONT, "cont")
    sab = mk(SAB, "sab")
    metals = [mk(ld, "m%d" % (i + 1)) for i, ld in enumerate(METALS)]
    vias = [mk(ld, "v%d" % (i + 1)) for i, ld in enumerate(VIAS)]
    # a via4 that lands on a MIM top plate connects MetalTop to the plate, not
    # to the Metal4 bottom plate underneath -- drop those cuts or every
    # capacitor reads as a short between its two terminals
    mim = mk(MIM, "mim")
    vias[-1] = vias[-1] - mim
    l2n.register(vias[-1], "v4_nomim")

    allwell = nwell + dnwell
    diff = comp - poly                     # conductor islands (channel removed)
    ndiff = diff & nplus
    pdiff = diff & pplus
    ntap = ndiff & allwell                 # n+ in nwell  -> well tap
    nsd = ndiff - allwell                  # n+ in psub   -> NMOS S/D (or n+ diode)
    psd = pdiff & allwell                  # p+ in nwell  -> PMOS S/D
    ptap = pdiff - allwell                 # p+ in psub   -> substrate tap
    # contacts land on poly or on diffusion
    cont_poly = cont & poly
    cont_diff = cont - poly

    layers = dict(ntap=ntap, nsd=nsd, psd=psd, ptap=ptap, poly=poly, nwell=allwell,
                  metals=metals, diff=diff)
    for name, reg in (("ntap", ntap), ("nsd", nsd), ("psd", psd), ("ptap", ptap),
                      ("allwell", allwell), ("cont_poly", cont_poly),
                      ("cont_diff", cont_diff), ("diffm", diff)):
        l2n.register(reg, name)

    if merge_implants:
        # salicide view: one conductor per COMP island, whatever the implant.
        # (SAB-blocked diffusion would not be salicided; none of our cells use it,
        # and treating it as salicided is the pessimistic choice.)
        l2n.connect(diff)
        l2n.connect(diff, cont_diff)
        # well tie: only the n+ portion ohmically contacts the well
        l2n.connect(ntap)
        l2n.connect(ntap, diff)
        l2n.connect(ntap, allwell)
        l2n.connect(ptap)
        l2n.connect(ptap, diff)
    else:
        for r in (ntap, nsd, psd, ptap):
            l2n.connect(r)
            l2n.connect(r, cont_diff)
        l2n.connect(ntap, allwell)
    l2n.connect(allwell)
    l2n.connect(poly)
    l2n.connect(poly, cont_poly)
    l2n.connect(cont_poly)
    l2n.connect(cont_diff)
    l2n.connect(cont_poly, metals[0])
    l2n.connect(cont_diff, metals[0])
    for i, m in enumerate(metals):
        l2n.connect(m)
        if i < len(vias):
            l2n.connect(m, vias[i])
            l2n.connect(vias[i])
            l2n.connect(vias[i], metals[i + 1])
    # all substrate taps share the global substrate
    l2n.connect_global(ptap, "SUBSTRATE")
    l2n.extract_netlist()
    return l2n, layers


def _labels(layout, top):
    out = []
    for i, ld in enumerate(LABELS):
        li = layout.find_layer(*ld)
        if li is None:
            continue
        it = top.begin_shapes_rec(li)
        while not it.at_end():
            s = it.shape()
            if s.is_text():
                t = s.text.transformed(it.trans())
                out.append((i, t.string, db.Point(t.x, t.y)))
            it.next()
    return out


def _net_names(l2n, layers, layout, top):
    """Map net -> set of label strings sitting on its metal."""
    names = {}
    for mi, text, pt in _labels(layout, top):
        net = l2n.probe_net(layers["metals"][mi], pt)
        if net is not None:
            names.setdefault(net.cluster_id, set()).add(text)
    return names


def check(path, topname=None, verbose=True, max_report=40):
    layout = db.Layout()
    layout.read(path)
    top = layout.cell(topname) if topname else layout.top_cell()
    if top is None:
        raise SystemExit("top cell %r not found in %s" % (topname, path))
    top.flatten(True)
    dbu = layout.dbu

    # ---- pass 1: implant-split view, pairwise butting check -------------------
    l2n, L = _extract(layout, top, merge_implants=False)
    names = _net_names(l2n, L, layout, top)

    def net_at(region_layer, poly):
        # probe at a point guaranteed inside the polygon
        box = poly.bbox()
        cands = [box.center()]
        # centre of the first trapezoid is always inside
        for tp in poly.decompose_trapezoids(db.Polygon.TD_simple) if hasattr(poly, "decompose_trapezoids") else []:
            cands.insert(0, tp.bbox().center())
            break
        for pt in cands:
            net = l2n.probe_net(region_layer, pt)
            if net is not None:
                return net
        return None

    def label_of(net):
        if net is None:
            return "<none>"
        s = names.get(net.cluster_id)
        if s:
            s = sorted(s, key=lambda t: (t.islower(), len(t), t))
            return "/".join(s[:4]) + ("/..." if len(s) > 4 else "")
        return net.expanded_name() or ("$%d" % net.cluster_id)

    violations = []
    pairs = 0
    for tap_name, sd_name, supply in (("ntap", "psd", "well"), ("ptap", "nsd", "substrate")):
        taps = L[tap_name].merged()
        sds = L[sd_name].merged()
        # touching = overlap after a 1 dbu grow of the tap
        for tp in taps.each():
            grown = db.Region(tp).sized(1)
            hit = sds.interacting(grown)
            if hit.is_empty():
                continue
            tnet = net_at(L[tap_name], tp)
            for sp in hit.each():
                pairs += 1
                snet = net_at(L[sd_name], sp)
                same = (tnet is not None and snet is not None
                        and tnet.cluster_id == snet.cluster_id)
                # a tap with no contact of its own floats to the neighbour: defer
                # to pass 2, which catches any resulting supply/signal merge.
                tap_isolated = tnet is None or not _has_metal(l2n, tnet, L)
                if not same and not tap_isolated:
                    c = sp.bbox().center()
                    violations.append((c.x * dbu, c.y * dbu, tap_name, label_of(tnet), label_of(snet)))

    # ---- pass 2: salicide view, no two distinct labelled nets may merge --------
    l2n_b, LB = _extract(layout, top, merge_implants=True)
    names_b = _net_names(l2n_b, LB, layout, top)
    merges = []
    for cid, labs in names_b.items():
        # the same net legitimately carries several labels in pass 1 too; only
        # report label sets that were on different nets in the implant-split view
        groups = {}
        for mi, text, pt in _labels(layout, top):
            if text not in labs:
                continue
            nb = l2n_b.probe_net(LB["metals"][mi], pt)
            if nb is None or nb.cluster_id != cid:
                continue
            na = l2n.probe_net(L["metals"][mi], pt)
            if na is not None:
                groups.setdefault(na.cluster_id, set()).add(text)
        if len(groups) > 1:
            merges.append(sorted("/".join(sorted(g, key=lambda t: (t.islower(), len(t), t))[:3]) for g in groups.values()))

    nets_a = _metal_net_count(l2n, L)
    nets_b = _metal_net_count(l2n_b, LB)

    if verbose:
        print("layout: %s  top: %s" % (path, top.name))
        print("butted tap/source-drain pairs examined: %d" % pairs)
        print("metal-bearing nets: implant-split view %d, salicide view %d" % (nets_a, nets_b))
        print("butted pairs on DIFFERENT nets (salicide shorts): %d" % len(violations))
        for v in violations[:max_report]:
            print("  (%.3f, %.3f) %s net=%s  touches S/D net=%s" % v)
        if len(violations) > max_report:
            print("  ... %d more" % (len(violations) - max_report))
        print("labelled nets merged by salicide: %d" % len(merges))
        for m in merges[:max_report]:
            print("  %d nets shorted together: %s%s" % (
                len(m), "  <->  ".join(m[:8]), "  <-> ..." if len(m) > 8 else ""))
    ok = not violations and not merges and nets_a == nets_b
    if verbose:
        print("RESULT: %s" % ("CLEAN" if ok else "FAIL"))
    return ok, violations, merges


def _has_metal(l2n, net, L):
    for m in L["metals"]:
        if not l2n.shapes_of_net(net, m, True).is_empty():
            return True
    return False


def _metal_net_count(l2n, L):
    n = 0
    for c in l2n.netlist().each_circuit():
        for net in c.each_net():
            if _has_metal(l2n, net, L):
                n += 1
    return n


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    ok, _, _ = check(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
    sys.exit(0 if ok else 1)
