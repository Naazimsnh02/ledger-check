#!/usr/bin/env python3
"""MERIDIAN DATA CENTER - DATA HALL 1 (dc_model hall_seed005_d100) - coordinated MEP model.

Builds the hall background (access floor, columns, racks, in-row and perimeter CRAHs,
PDUs, cold-aisle containment, sprinkler heads) and the three routed services
(telecom cable tray CT-1, busway BW-1, chilled water CHW-1) as an IFC4 file.

Everything read off the seven drawing sheets (A-101, A-301, A-601, A-602, M-101, E-101,
F-101, revision 2 of 2026-07-27) is baked in below as literals; the PNGs are never read.

Routing zone: A-602 detail 4 / A-301 section 1 - the sprinkler standoff (deflector
+3024.6 - 460 = +2564.6) falls below the 2600 minimum clear height, "NO OVERHEAD PATHWAY
ZONE IN THIS HALL"; all services therefore run in the 545 mm under-floor pathway zone
(-600 top of slab to -55 = 20 mm below the 35 mm panel, A-301 note 3).

Usage:  python3 solution.py [out.ifc]      (default: model.ifc next to this script)
Also writes reconciliation.json next to the IFC.
Units: millimetres throughout (IFC project length unit = mm).
"""
import sys
import os
import math
import json
import hashlib

import numpy as np
import ifcopenshell
import ifcopenshell.guid

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_PATH = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "model.ifc")

# =====================================================================================
# 1. DRAWING DATA (literals)
# =====================================================================================
TILE = 600.0                       # A-101 note 3 / A-602: 600 tile grid, origin SW internal corner
ROOM = [(0, 0), (27000, 0), (27000, 15600), (18600, 15600), (18600, 24000), (0, 24000)]  # A-101 dims
FF = 0.0                           # A-602 finished floor
SLAB_TOP = -600.0                  # A-602 top of structural slab
PANEL_THK = 35.0                   # A-602 access floor panel
SOFFIT = 3050.0                    # A-602 ceiling slab soffit; A-301 column height
CLEAR_HEIGHT = 2600.0              # A-602 minimum clear height
STANDOFF = 460.0                   # A-602 sprinkler standoff
DEFLECTOR = SOFFIT - 25.4          # A-301 "SPRINKLER DEFLECTOR PLANE, 25.4 BELOW SOFFIT" (A-602 det.4 rounds to +3025)
TRAY_PANEL_CLEAR = 20.0            # A-301 note 3 / det.2: 20 clear under panel
CAB_HEIGHT = 2000.0                # A-601 cabinet height
COL_SIZE = 600.0                   # one tile square on M-101 / F-101 det.2
GRID_X = {"A": 7050.0, "B": 14250.0, "C": 21450.0}   # A-101 structural grid 7050/7200/7200
GRID_Y = {"1": 7050.0, "2": 14250.0, "3": 21450.0}   # A-101 structural grid 7050/7200/7200


def col_index(letters):
    """A-601 tile column letters: A=0 .. Z=25, AA=26 ... (plan axis labels AA..BT are the
    same grid written zero-padded: plan 'AA'=0, 'BT'=45)."""
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def tile_xy(addr):
    letters = "".join(c for c in addr if c.isalpha())
    num = int("".join(c for c in addr if c.isdigit()))
    return col_index(letters) * TILE, (num - 1) * TILE


CAB_TYPES = {  # A-601 cabinet type schedule
    "C2": dict(w=600.0, d=1070.0, desc="SERVER CABINET, 600 WIDE, SHALLOW"),
    "C1": dict(w=600.0, d=1200.0, desc="SERVER CABINET, 600 WIDE"),
    "N2": dict(w=800.0, d=1070.0, desc="DISTRIBUTOR CABINET, 800 WIDE, SHALLOW"),
    "N1": dict(w=800.0, d=1200.0, desc="DISTRIBUTOR CABINET, 800 WIDE"),
}
ROWS = {  # A-601 cabinet schedule (bay sequence west to east)
    "A": dict(qty=26, first="D05", last="AJ05", depth=1200.0, front="SOUTH",
              seq="4C1 CU 4C1 N1 4C1 CU CA 7C1 SP CU 6C1"),
    "B": dict(qty=21, first="D10", last="AI10", depth=1070.0, front="NORTH",
              seq="4C2 CU 3C2 2-600 2C2 2N2 CU CA 2C2 2-600 3C2 CU SP 5C2 2-600"),
    "C": dict(qty=20, first="D14", last="AH14", depth=1200.0, front="SOUTH",
              seq="4C1 CU 3C1 2-600 2C1 CU 2C1 CA N1 2-600 4C1 SP CU 4C1 2-600"),
    "D": dict(qty=27, first="D19", last="AK19", depth=1070.0, front="NORTH",
              seq="5C2 CU 3C2 2N2 3C2 CU CA 8C2 SP CU 6C2"),
}
CROSS_AISLE_EAST = 12600.0   # A-101 note 5: east edge common to every row (row D 20400 overall, last tile AK19)
CAB_KW, CAB_LOAD = 8.0, 1363.0
INROW_CRAH = {"A": (600.0, 1200.0), "C": (600.0, 1200.0), "B": (600.0, 1070.0), "D": (600.0, 1070.0)}
PERIM_CRAH = [("CRAH-01", "B01"), ("CRAH-02", "P01"), ("CRAH-03", "AC01"), ("CRAH-04", "AQ01")]
PERIM_SIZE = (1200.0, 900.0)
# A-601 PDU schedule; x set out = row's last cabinet + 1800 (E-101 measured: PDU-03 at 22400 in tile AL14)
PDUS = [  # tag, row, tile, x0
    ("PDU-01", "A", "AN05", 23400.0),
    ("PDU-02", "B", "AM10", 22800.0),
    ("PDU-03", "C", "AL14", 22400.0),
    ("PDU-04", "D", "AO19", 24000.0),
]
PDU_W, PDU_D, PDU_H = 762.0, 813.0, 1959.0
# A-602 cold-aisle containment CAC-BC
ROOF_UNDERSIDE, ROOF_THK, ROOF_WIDTH = 2000.0, 55.5, 1530.0
DOOR_THK, DOOR_H = 60.0, 2055.5
CONTAIN_RUNS = [(1800.0, 11200.0), (12600.0, 21000.0)]  # A-101: west end, break at cross aisle, east end
# F-101 sprinklers: 94 ceiling heads (1250 / 2500 TYP grid, relocations as drawn) + 10 in-aisle
CEIL_HEADS = []
for _y in (1250, 3750, 6250, 8750, 11250):
    for _i in range(11):
        CEIL_HEADS.append((1250.0 + 2500.0 * _i, float(_y)))
for _x in (1250, 3750, 6250, 8750, 11250, 13750, 16250, 21250):
    CEIL_HEADS.append((float(_x), 13750.0))
for _x in (18750, 23750, 26250):
    CEIL_HEADS.append((float(_x), 14350.0))
for _y in (16250, 18750, 21250, 23750):
    for _x in (1250, 3750, 6250, 8750, 11250, 13750, 17350):
        CEIL_HEADS.append((float(_x), float(_y)))
INAISLE_Y = 7135.0     # centre of the B/C cold aisle (6470 .. 7800)
INAISLE_X = [2298.0, 4280.0, 6224.0, 7824.0, 10873.0, 13274.0, 15027.0, 16856.0, 18685.0, 20477.0]
INAISLE_DEFLECTOR = 1890.0   # A-301 detail 3
HEAD_R = 20.0                # modelled head body radius (deflector to hanger)

# Service entries (M-101 / E-101: west wall, 12470 from the south wall)
ENTRY_CHW = (0.0, 12470.0)
ENTRY_POWER_TELECOM = (0.0, 12470.0)

# Pathway sections (A-602 / E-101 / M-101)
TRAY_W, TRAY_H = 683.0, 127.0
BUS_W, BUS_H = 128.0, 147.0
PIPE_OD_BARE = 114.3
PIPE_OD = 168.3              # M-101 note 4: OD over insulation (jacket to next ASTM C585 size)
PIPE_INS = (PIPE_OD - PIPE_OD_BARE) / 2.0
BUS_SUPPORT_MAX = 1500.0     # E-101 note 4
BUS_SUPPORT_PITCH = 1450.0   # placed at <= 1450 c/c (inside the 1500 maximum)
SUPPORT_LEN = 100.0

# =====================================================================================
# 2. DERIVED BACKGROUND GEOMETRY
# =====================================================================================

def expand_seq(seq):
    out = []
    for term in seq.split():
        if term in ("CU", "SP", "CA"):
            out.append(term)
            continue
        if "-" in term:
            cnt, w = term.split("-")
            out += [("OMIT", float(w))] * int(cnt)
            continue
        i = 0
        while term[i].isdigit():
            i += 1
        cnt = int(term[:i]) if i else 1
        out += [term[i:]] * cnt
    return out


def bay_width(t):
    if t in ("CU", "SP"):
        return 600.0
    if isinstance(t, tuple):
        return t[1]
    return CAB_TYPES[t]["w"]


RACKS, INROW = [], []
ROW_INFO = {}
for rname, r in ROWS.items():
    x, y0 = tile_xy(r["first"])
    bays = expand_seq(r["seq"])
    ca = bays.index("CA")
    rack_n = crah_n = 0
    elems = []
    for i, t in enumerate(bays):
        if t == "CA":
            x = CROSS_AISLE_EAST
            continue
        w = bay_width(t)
        if t == "CU":
            crah_n += 1
            cw, cd = INROW_CRAH[rname]
            INROW.append(dict(tag="CRAH-%s%02d" % (rname, crah_n), row=rname, x0=x, y0=y0, w=cw, d=cd,
                              front=r["front"]))
            elems.append((x, x + w))
        elif t in CAB_TYPES:
            rack_n += 1
            ct = CAB_TYPES[t]
            RACKS.append(dict(tag="RACK-%s%02d" % (rname, rack_n), row=rname, bay=i + 1, type=t, x0=x, y0=y0,
                              w=ct["w"], d=ct["d"], front=r["front"]))
            elems.append((x, x + w))
        x += w
    assert rack_n == r["qty"], (rname, rack_n)
    assert abs(ROWS[rname]["depth"] - RACKS[-1]["d"]) < 1e-9
    lx, ly = tile_xy(r["last"])
    last = [k for k in RACKS if k["row"] == rname][-1]
    assert lx <= last["x0"] < lx + TILE and ly <= last["y0"] < ly + TILE, rname
    ROW_INFO[rname] = dict(y0=y0, depth=r["depth"], yc=y0 + r["depth"] / 2.0,
                           x0=min(e[0] for e in elems), x1=max(e[1] for e in elems),
                           front_y=(y0 if r["front"] == "SOUTH" else y0 + r["depth"]))
assert len(RACKS) == 94 and len(INROW) == 12

PERIM = []
for tag, tile in PERIM_CRAH:
    x0, y0 = tile_xy(tile)
    PERIM.append(dict(tag=tag, x0=x0, y0=y0, w=PERIM_SIZE[0], d=PERIM_SIZE[1], front="NORTH"))

PDU_LIST = []
for tag, row, tile, x0 in PDUS:
    tx, ty = tile_xy(tile)
    fy = ROW_INFO[row]["front_y"]
    front = ROWS[row]["front"]
    y0 = fy if front == "SOUTH" else fy - PDU_D
    assert tx <= x0 < tx + TILE and ty <= y0 < ty + TILE, tag
    PDU_LIST.append(dict(tag=tag, row=row, tile=tile, x0=x0, y0=y0, w=PDU_W, d=PDU_D, front=front))

COLUMNS = []
for gy in ("1", "2", "3"):
    for gx in ("A", "B", "C"):
        cx, cy = GRID_X[gx], GRID_Y[gy]
        if cx > 18600 and cy > 15600:      # A-101 keyed note 1: no slab, outside the room
            continue
        COLUMNS.append(dict(tag="COL-%s%s" % (gx, gy), x=cx, y=cy))
assert len(COLUMNS) == 8

AISLE_Y0 = ROW_INFO["B"]["front_y"]     # 6470
AISLE_Y1 = ROW_INFO["C"]["front_y"]     # 7800
OVERHANG = (ROOF_WIDTH - (AISLE_Y1 - AISLE_Y0)) / 2.0
ROOF_Y0, ROOF_Y1 = AISLE_Y0 - OVERHANG, AISLE_Y1 + OVERHANG
ROOFS, DOORS = [], []
for (a, b) in CONTAIN_RUNS:
    # end doors stand inside the aisle, flush with the row ends (cross aisle and west strip
    # stay clear, A-101 keyed notes 2 and 5); the roof spans between the doors
    DOORS += [(a, a + DOOR_THK), (b - DOOR_THK, b)]
    a, b = a + DOOR_THK, b - DOOR_THK
    cuts = sorted(c["x"] for c in COLUMNS if a < c["x"] < b and ROOF_Y0 < c["y"] < ROOF_Y1)
    xs = [a]
    for cx in cuts:
        xs += [cx - COL_SIZE / 2, cx + COL_SIZE / 2]
    xs.append(b)
    for i in range(0, len(xs), 2):
        ROOFS.append((xs[i], xs[i + 1]))
assert len(ROOFS) == 4 and len(DOORS) == 4    # A-602: ROOF PANELS 4, END DOORS 4

# =====================================================================================
# 3. ROUTES (under-floor pathway zone)
# =====================================================================================
# Tiers (z of body bottom/top).  CHW kept low (leak), tray/busway high; CHW insulated top
# even with a further 25.4 mm (radius 109.55, top -370.45) stays 183.45 mm below the tray
# bottom (-187) and 163.45 mm below the busway bottom (-207).
TRAY_TOP = -60.0                     # <= -55 (20 clear under 35 panel), 5 mm inside
BUS_TOP = -60.0
TRAY_Z = (TRAY_TOP - TRAY_H, TRAY_TOP)
BUS_Z = (BUS_TOP - BUS_H, BUS_TOP)
CHW_ZC = -480.0

# Each service: nodes {name:(x,y)} and edges (upstream, downstream) rooted at the entry.
TRAY = dict(
    service="TELECOM", tag="CT-1", kind="tray", w=TRAY_W, h=TRAY_H, z=TRAY_Z,
    nodes={"E": (0.0, 12114.0), "T1": (1018.0, 12114.0), "T2": (1018.0, 9860.0), "T3": (1018.0, 5177.0),
           "CD": (18920.0, 9860.0), "AB": (18540.0, 5177.0)},
    edges=[("E", "T1", "ENTRY"), ("T1", "T2", "TRUNK"), ("T2", "T3", "TRUNK"),
           ("T2", "CD", "ROW RUN C/D"), ("T3", "AB", "ROW RUN A/B")],
)
BUS = dict(
    service="POWER", tag="BW-1", kind="busway", w=BUS_W, h=BUS_H, z=BUS_Z,
    nodes={"E": (0.0, 12826.0), "B1": (1730.0, 12826.0), "B2": (1730.0, 10572.0),
           "B3": (19290.0, 10572.0), "B4": (19290.0, 4465.0), "AB": (2550.0, 4465.0)},
    edges=[("E", "B1", "ENTRY"), ("B1", "B2", "TRUNK"), ("B2", "B3", "ROW RUN C/D"),
           ("B3", "B4", "CONNECTOR"), ("B4", "AB", "ROW RUN A/B")],
)
CHW = dict(
    service="CHILLED WATER", tag="CHW-1", kind="pipe", w=PIPE_OD, h=PIPE_OD,
    z=(CHW_ZC - PIPE_OD / 2, CHW_ZC + PIPE_OD / 2),
    nodes={"E": (0.0, 12470.0), "C1": (1550.0, 12470.0), "C2": (1550.0, 9400.0), "C3": (1550.0, 3983.0),
           "C4": (1550.0, 2370.0), "CD": (18920.0, 9400.0), "C6": (9600.0, 3983.0), "C7": (17400.0, 3983.0),
           "C8": (24420.0, 3983.0), "C9": (24420.0, 1830.0), "S2": (9600.0, 2402.0), "S3": (17400.0, 2402.0)},
    edges=[("E", "C1", "ENTRY"), ("C1", "C2", "TRUNK"), ("C2", "C3", "TRUNK"), ("C3", "C4", "Tap CRAH-01"),
           ("C2", "CD", "ROW RUN C/D"), ("C3", "C6", "ROW RUN A/B"), ("C6", "C7", "ROW RUN A/B"),
           ("C7", "C8", "ROW RUN A/B"), ("C8", "C9", "Tap CRAH-04"), ("C6", "S2", "Tap CRAH-02"),
           ("C7", "S3", "Tap CRAH-03")],
)
SERVICES = [TRAY, BUS, CHW]


def seg_bodies(svc):
    """Per edge: axis (node to node) and a body box that never overlaps another body of the
    same run: at a straight joint or tee the collinear pieces meet at the node plane; at a
    corner the first piece carries the corner square (extended by w/2), the next piece
    starts at its face; tee branches start at the trunk face."""
    nodes, edges = svc["nodes"], svc["edges"]
    half = svc["w"] / 2.0
    inc = {}
    for i, (a, b, _) in enumerate(edges):
        inc.setdefault(a, []).append(i)
        inc.setdefault(b, []).append(i)

    def direc(i, at):
        a, b, _ = edges[i]
        p, q = (nodes[a], nodes[b]) if at == a else (nodes[b], nodes[a])
        d = (np.sign(q[0] - p[0]), np.sign(q[1] - p[1]))
        return d

    # adjustment (along the edge's own direction, measured outward from the node) per (edge,node)
    adj = {}
    for n, lst in inc.items():
        if len(lst) == 1:
            adj[(lst[0], n)] = 0.0
            continue
        dirs = {i: direc(i, n) for i in lst}
        primary = None
        for i in lst:
            for j in lst:
                if i < j and dirs[i][0] == -dirs[j][0] and dirs[i][1] == -dirs[j][1]:
                    primary = (i, j)
        if primary:
            for i in lst:
                adj[(i, n)] = 0.0 if i in primary else -half
        else:
            first = min(lst)          # upstream edge carries the corner square
            for i in lst:
                adj[(i, n)] = half if i == first else -half
    out = []
    for i, (a, b, role) in enumerate(edges):
        pa, pb = np.array(nodes[a], float), np.array(nodes[b], float)
        d = pb - pa
        L = float(np.linalg.norm(d))
        u = d / L
        # body start = pa - u*adj_a(outward from a is -u); body end = pb + u*adj_b
        s = pa - u * adj[(i, a)]
        e = pb + u * adj[(i, b)]
        lo, hi = np.minimum(s, e), np.maximum(s, e)
        if abs(u[0]) > 0.5:
            box = (lo[0], pa[1] - half, hi[0], pa[1] + half)
        else:
            box = (pa[0] - half, lo[1], pa[0] + half, hi[1])
        out.append(dict(i=i, a=a, b=b, role=role, pa=tuple(pa), pb=tuple(pb), L=L,
                        axis="X" if abs(u[0]) > 0.5 else "Y", box=box))
    return out


for _s in SERVICES:
    _s["segs"] = seg_bodies(_s)


def box_gap(b1, z1, b2, z2):
    gx = max(b2[0] - b1[2], b1[0] - b2[2])
    gy = max(b2[1] - b1[3], b1[1] - b2[3])
    gz = max(z2[0] - z1[1], z1[0] - z2[1])
    return max(gx, gy, gz)


# busway supports
SUPPORTS = []
for sg in BUS["segs"]:
    L = sg["L"]
    n = int(math.ceil(L / BUS_SUPPORT_PITCH))
    pa, pb = np.array(sg["pa"]), np.array(sg["pb"])
    for k in range(n + 1):
        t = k / n
        if sg["i"] > 0 and k == 0:
            continue                    # shared node already has a support
        p = pa + (pb - pa) * t
        if sg["axis"] == "X":
            x0 = min(max(p[0] - SUPPORT_LEN / 2, sg["box"][0]), sg["box"][2] - SUPPORT_LEN)
            box = (x0, sg["box"][1], x0 + SUPPORT_LEN, sg["box"][3])
        else:
            y0 = min(max(p[1] - SUPPORT_LEN / 2, sg["box"][1]), sg["box"][3] - SUPPORT_LEN)
            box = (sg["box"][0], y0, sg["box"][2], y0 + SUPPORT_LEN)
        SUPPORTS.append(dict(box=box, seg=sg["i"]))

# =====================================================================================
# 4. IFC WRITING
# =====================================================================================
f = ifcopenshell.file(schema="IFC4")


def guid(key):
    return ifcopenshell.guid.compress(hashlib.md5(key.encode("utf-8")).hexdigest())


def P3(x, y, z):
    return f.createIfcCartesianPoint((float(x), float(y), float(z)))


def P2(x, y):
    return f.createIfcCartesianPoint((float(x), float(y)))


def D3(x, y, z):
    return f.createIfcDirection((float(x), float(y), float(z)))


def ax3(o=(0, 0, 0), z=None, x=None):
    return f.createIfcAxis2Placement3D(P3(*o), D3(*z) if z else None, D3(*x) if x else None)


origin = ax3()
units = f.createIfcUnitAssignment([
    f.createIfcSIUnit(None, "LENGTHUNIT", "MILLI", "METRE"),
    f.createIfcSIUnit(None, "AREAUNIT", None, "SQUARE_METRE"),
    f.createIfcSIUnit(None, "VOLUMEUNIT", None, "CUBIC_METRE"),
    f.createIfcSIUnit(None, "PLANEANGLEUNIT", None, "RADIAN"),
])
ctx = f.createIfcGeometricRepresentationContext(None, "Model", 3, 1.0e-5, origin,
                                                f.createIfcDirection((0.0, 1.0)))
body_ctx = f.createIfcGeometricRepresentationSubContext("Body", "Model", None, None, None, None, ctx, None,
                                                        "MODEL_VIEW", None)
axis_ctx = f.createIfcGeometricRepresentationSubContext("Axis", "Model", None, None, None, None, ctx, None,
                                                        "GRAPH_VIEW", None)
project = f.createIfcProject(guid("project"), None, "MDC-2026-014 MERIDIAN DATA CENTER PHASE 1", None, None,
                             None, None, [ctx], units)
site_pl = f.createIfcLocalPlacement(None, ax3())
site = f.createIfcSite(guid("site"), None, "MERIDIAN DATA CENTER", None, None, site_pl, None, None, "ELEMENT",
                       None, None, None, None, None)
bldg_pl = f.createIfcLocalPlacement(site_pl, ax3())
bldg = f.createIfcBuilding(guid("building"), None, "PHASE 1", None, None, bldg_pl, None, None, "ELEMENT",
                           None, None, None)
storey_pl = f.createIfcLocalPlacement(bldg_pl, ax3())
storey = f.createIfcBuildingStorey(guid("storey"), None, "DATA HALL 1 LEVEL", None, None, storey_pl, None, None,
                                   "ELEMENT", 0.0)
space_pl = f.createIfcLocalPlacement(storey_pl, ax3())
space = f.createIfcSpace(guid("space"), None, "DATA HALL 1", "Data hall (room outline per A-101)", None,
                         space_pl, None, "DATA HALL 1", "ELEMENT", "INTERNAL", 0.0)
f.createIfcRelAggregates(guid("agg-proj"), None, None, None, project, [site])
f.createIfcRelAggregates(guid("agg-site"), None, None, None, site, [bldg])
f.createIfcRelAggregates(guid("agg-bldg"), None, None, None, bldg, [storey])
f.createIfcRelAggregates(guid("agg-storey"), None, None, None, storey, [space])

CONTAINED = []
PSET_N = [0]


def val(v):
    if isinstance(v, bool):
        return f.create_entity("IfcBoolean", v)
    if isinstance(v, int):
        return f.create_entity("IfcInteger", v)
    if isinstance(v, float):
        return f.create_entity("IfcReal", round(v, 4))
    return f.create_entity("IfcLabel", str(v))


def add_pset(obj, name, props):
    PSET_N[0] += 1
    ps = f.createIfcPropertySet(guid("pset-%d-%s" % (PSET_N[0], name)), None, name, None,
                                [f.createIfcPropertySingleValue(k, None, val(v), None) for k, v in props.items()])
    f.createIfcRelDefinesByProperties(guid("rdp-%d-%s" % (PSET_N[0], name)), None, None, None, [obj], ps)


def extrusion(profile, depth, pos=None, direction=(0.0, 0.0, 1.0)):
    return f.createIfcExtrudedAreaSolid(profile, pos or ax3(), D3(*direction), float(depth))


def rect(xdim, ydim):
    return f.createIfcRectangleProfileDef("AREA", None, f.createIfcAxis2Placement2D(P2(0, 0), None),
                                          float(xdim), float(ydim))


def body_rep(items):
    return f.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", items)


def place(o, z=None, x=None):
    return f.createIfcLocalPlacement(storey_pl, ax3(o, z, x))


def make(cls, key, name, placement, reps, **kw):
    pds = f.createIfcProductDefinitionShape(None, None, reps) if reps else None
    e = f.create_entity(cls, GlobalId=guid(key), Name=name, ObjectPlacement=placement, Representation=pds,
                        Tag=name, **kw)
    CONTAINED.append(e)
    return e


def box_element(cls, key, name, x0, y0, z0, w, d, h, front="NORTH", **kw):
    """Box w (x) by d (y) by h, footprint centre at (x0+w/2, y0+d/2). Local +Y is the
    front; SOUTH facing = 180 deg rotation about the footprint centre."""
    cx, cy = x0 + w / 2.0, y0 + d / 2.0
    xdir = (1.0, 0.0, 0.0) if front == "NORTH" else (-1.0, 0.0, 0.0)
    pl = place((cx, cy, z0), (0.0, 0.0, 1.0), xdir)
    rep = body_rep([extrusion(rect(w, d), h)])
    return make(cls, key, name, pl, [rep], **kw)


# ---- access floor -------------------------------------------------------------------
pts = [P2(x, y) for x, y in ROOM] + [P2(*ROOM[0])]
floor_prof = f.createIfcArbitraryClosedProfileDef("AREA", "ACCESS FLOOR OUTLINE", f.createIfcPolyline(pts))
floor = make("IfcCovering", "access-floor", "ACCESS FLOOR", place((0, 0, FF - PANEL_THK)),
             [body_rep([extrusion(floor_prof, PANEL_THK)])], PredefinedType="FLOORING",
             ObjectType="AccessFloor")
add_pset(floor, "Pset_DCM_AccessFloor", {"TopElevation": FF, "PanelThickness": PANEL_THK, "TileSize": TILE,
                                         "PlenumBottom": SLAB_TOP, "Source": "A-301 det.2 / A-602"})

# ---- columns ------------------------------------------------------------------------
for c in COLUMNS:
    e = box_element("IfcColumn", c["tag"], c["tag"], c["x"] - COL_SIZE / 2, c["y"] - COL_SIZE / 2, FF,
                    COL_SIZE, COL_SIZE, SOFFIT - FF, PredefinedType="COLUMN")
    add_pset(e, "Pset_DCM_Column", {"GridRef": c["tag"][4:], "X": c["x"], "Y": c["y"], "Size": COL_SIZE,
                                    "BottomElevation": FF, "TopElevation": SOFFIT})

# ---- racks --------------------------------------------------------------------------
for r in RACKS:
    e = box_element("IfcFurniture", r["tag"], r["tag"], r["x0"], r["y0"], FF, r["w"], r["d"], CAB_HEIGHT,
                    front=r["front"], PredefinedType="USERDEFINED", ObjectType="Rack")
    tx = int(r["x0"] // TILE)
    add_pset(e, "Pset_DCM_Rack", {
        "Tag": r["tag"], "Row": r["row"], "BayIndex": r["bay"], "CabinetType": r["type"],
        "Description": CAB_TYPES[r["type"]]["desc"], "Width": r["w"], "Depth": r["d"], "Height": CAB_HEIGHT,
        "RU": 42, "FrontFacing": r["front"], "RotationDeg": 0.0 if r["front"] == "NORTH" else 180.0,
        "TileColumn": tx, "TileRow": int(r["y0"] // TILE) + 1, "OriginX": r["x0"], "OriginY": r["y0"],
        "kWPerCabinet": CAB_KW, "LoadKg": CAB_LOAD})

# ---- CRAHs --------------------------------------------------------------------------
for c in PERIM + INROW:
    inrow = "row" in c
    e = box_element("IfcUnitaryEquipment", c["tag"], c["tag"], c["x0"], c["y0"], FF, c["w"], c["d"], 2000.0,
                    front=c["front"], PredefinedType="USERDEFINED", ObjectType="CRAH")
    add_pset(e, "Pset_DCM_CRAH", {
        "Tag": c["tag"], "Placement": "IN ROW" if inrow else "PERIMETER", "Row": c.get("row", "PERIMETER"),
        "Width": c["w"], "Depth": c["d"], "Height": 2000.0, "CapacityKW": 50.0 if inrow else 100.0,
        "AirflowM3h": 9000.0 if inrow else 20000.0, "FrontFacing": c["front"],
        "RotationDeg": 0.0 if c["front"] == "NORTH" else 180.0, "OriginX": c["x0"], "OriginY": c["y0"],
        "Service": "CHILLED WATER, DN50" if inrow else "CHILLED WATER, DN100",
        "ServiceClearance": 914.0 if inrow else 0.0})

# ---- PDUs ---------------------------------------------------------------------------
PDU_ENT = []
for p in PDU_LIST:
    e = box_element("IfcElectricDistributionBoard", p["tag"], p["tag"], p["x0"], p["y0"], FF, p["w"], p["d"],
                    PDU_H, front=p["front"], PredefinedType="USERDEFINED", ObjectType="PDU")
    PDU_ENT.append((p, e))

# ---- containment --------------------------------------------------------------------
for i, (a, b) in enumerate(ROOFS):
    e = make("IfcBuildingElementProxy", "roof-%d" % i, "CAC-BC ROOF PANEL %d" % (i + 1),
             place((a, ROOF_Y0, ROOF_UNDERSIDE)),
             [body_rep([extrusion(f.createIfcRectangleProfileDef(
                 "AREA", None, f.createIfcAxis2Placement2D(P2((b - a) / 2, (ROOF_Y1 - ROOF_Y0) / 2), None),
                 b - a, ROOF_Y1 - ROOF_Y0), ROOF_THK)])],
             PredefinedType="USERDEFINED", ObjectType="ContainmentRoof")
    add_pset(e, "Pset_DCM_Containment", {"Tag": "CAC-BC", "Part": "ROOF PANEL", "Contains": "ROWS B / C",
                                         "RoofUnderside": ROOF_UNDERSIDE, "RoofThickness": ROOF_THK,
                                         "RoofWidth": ROOF_WIDTH, "X0": a, "X1": b})
for i, (a, b) in enumerate(DOORS):
    w = AISLE_Y1 - AISLE_Y0
    e = make("IfcDoor", "door-%d" % i, "CAC-BC END DOOR %d" % (i + 1), place((a, AISLE_Y0, FF)),
             [body_rep([extrusion(f.createIfcRectangleProfileDef(
                 "AREA", None, f.createIfcAxis2Placement2D(P2((b - a) / 2, w / 2), None), b - a, w), DOOR_H)])],
             OverallHeight=DOOR_H, OverallWidth=w, PredefinedType="DOOR")
    add_pset(e, "Pset_DCM_Containment", {"Tag": "CAC-BC", "Part": "END DOOR", "DoorThickness": DOOR_THK,
                                         "DoorHeight": DOOR_H, "X0": a, "X1": b})

# ---- routes -------------------------------------------------------------------------
SYS_CLASS = {"tray": ("IfcCableCarrierSegment", "CABLETRAYSEGMENT", "CABLECARRIER", "DATA"),
             "busway": ("IfcCableSegment", "BUSBARSEGMENT", "CABLE", "ELECTRICAL"),
             "pipe": ("IfcPipeSegment", "RIGIDSEGMENT", "PIPE", "CHILLEDWATER")}
OBJTYPE = {"tray": "CableTray", "busway": "Busway", "pipe": "ChilledWater"}
SEG_ENT = {}
for svc in SERVICES:
    cls, ptype, porttype, systype = SYS_CLASS[svc["kind"]]
    z0, z1 = svc["z"]
    zc = (z0 + z1) / 2.0
    system = f.createIfcDistributionSystem(guid("sys-" + svc["tag"]), None, svc["tag"] + " " + svc["service"],
                                           None, None, None, systype)
    f.createIfcRelServicesBuildings(guid("rsb-" + svc["tag"]), None, None, None, system, [bldg])
    members, ports = [], {}
    for sg in svc["segs"]:
        x0, y0, x1, y1 = sg["box"]
        if sg["axis"] == "X":
            o, zdir, xdir, length = (x0, (y0 + y1) / 2, zc), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), x1 - x0
            ax_a = (sg["pa"][0] - x0, 0.0, 0.0)
            ax_b = (sg["pb"][0] - x0, 0.0, 0.0)
            # local: X=world Y, Y=world Z, Z=world X -> axis points expressed in local coords
            ax_a, ax_b = (0.0, 0.0, ax_a[0]), (0.0, 0.0, ax_b[0])
        else:
            o, zdir, xdir, length = ((x0 + x1) / 2, y0, zc), (0.0, 1.0, 0.0), (-1.0, 0.0, 0.0), y1 - y0
            ax_a, ax_b = (0.0, 0.0, sg["pa"][1] - y0), (0.0, 0.0, sg["pb"][1] - y0)
        if svc["kind"] == "pipe":
            prof = f.createIfcCircleProfileDef("AREA", None, f.createIfcAxis2Placement2D(P2(0, 0), None),
                                               PIPE_OD / 2.0)
        else:
            prof = rect(svc["w"], svc["h"])
        body = body_rep([extrusion(prof, length)])
        axis = f.createIfcShapeRepresentation(axis_ctx, "Axis", "Curve3D",
                                              [f.createIfcPolyline([P3(*ax_a), P3(*ax_b)])])
        name = "%s-%02d" % (svc["tag"], sg["i"] + 1)
        e = make(cls, "seg-%s-%d" % (svc["tag"], sg["i"]), name, place(o, zdir, xdir), [body, axis],
                 PredefinedType=ptype,
                 ObjectType=OBJTYPE[svc["kind"]] + (" Tap" if sg["role"].startswith("Tap") else ""))
        SEG_ENT[(svc["tag"], sg["i"])] = e
        members.append(e)
        props = {
            "Service": svc["service"], "Tag": svc["tag"], "SegmentIndex": sg["i"] + 1, "Role": sg["role"],
            "FromNode": sg["a"], "ToNode": sg["b"],
            "StartX": sg["pa"][0], "StartY": sg["pa"][1], "StartZ": zc,
            "EndX": sg["pb"][0], "EndY": sg["pb"][1], "EndZ": zc, "CentrelineLength": sg["L"],
            "ElevationBottom": z0, "ElevationTop": z1, "ElevationCentre": zc,
            "Zone": "UNDERFLOOR", "Tier": "UF-%s" % ("LOW" if svc["kind"] == "pipe" else "HIGH"),
            "LengthUnderFloor": sg["L"], "LengthOverhead": 0.0, "LengthInClearBand": 0.0,
        }
        if svc["kind"] == "pipe":
            props.update({"OuterDiameterBare": PIPE_OD_BARE, "InsulationThickness": PIPE_INS,
                          "OverallDiameter": PIPE_OD, "NominalSize": "DN100"})
        else:
            props.update({"Width": svc["w"], "Height": svc["h"]})
        if sg["role"].startswith("Tap"):
            props["Termination"] = sg["role"].replace("Tap ", "")
        add_pset(e, "Pset_DCM_Route", props)
        for end, node, flow in (("S", sg["a"], "SINK"), ("E", sg["b"], "SOURCE")):
            nx, ny = svc["nodes"][node]
            pt = f.createIfcDistributionPort(guid("port-%s-%d-%s" % (svc["tag"], sg["i"], end)), None,
                                             "%s-%s" % (name, end), None, None, place((nx, ny, zc)), None,
                                             flow, porttype, systype)
            ports[(sg["i"], end)] = pt
        f.createIfcRelNests(guid("nest-%s-%d" % (svc["tag"], sg["i"])), None, None, None, e,
                            [ports[(sg["i"], "S")], ports[(sg["i"], "E")]])
    # connect ports at nodes (rooted tree: incoming edge end -> outgoing edge starts)
    for sg in svc["segs"]:
        outs = [s2 for s2 in svc["segs"] if s2["a"] == sg["b"]]
        if not outs:
            continue
        # collinear continuation first
        outs.sort(key=lambda s2: 0 if s2["axis"] == sg["axis"] else 1)
        prev = ports[(sg["i"], "E")]
        for k, s2 in enumerate(outs):
            nxt = ports[(s2["i"], "S")]
            f.createIfcRelConnectsPorts(guid("conn-%s-%d-%d" % (svc["tag"], sg["i"], s2["i"])), None, None, None,
                                        prev, nxt, None)
            prev = nxt
    f.createIfcRelAssignsToGroup(guid("grp-" + svc["tag"]), None, None, None, members, None, system)
    svc["system"] = system
    svc["members"] = members

# busway supports
for k, s in enumerate(SUPPORTS):
    x0, y0, x1, y1 = s["box"]
    e = make("IfcBuildingElementProxy", "bw-support-%d" % k, "BW-1 SUPPORT %02d" % (k + 1),
             place(((x0 + x1) / 2, (y0 + y1) / 2, SLAB_TOP)),
             [body_rep([extrusion(rect(x1 - x0, y1 - y0), BUS_Z[0] - SLAB_TOP)])],
             PredefinedType="USERDEFINED", ObjectType="Busway Support")
    add_pset(e, "Pset_DCM_Support", {"Service": "POWER", "Tag": "BW-1", "SupportsSegment": k and s["seg"] + 1 or 1,
                                     "CentreX": (x0 + x1) / 2, "CentreY": (y0 + y1) / 2,
                                     "MaxSpacingAllowed": BUS_SUPPORT_MAX, "DesignPitchMax": BUS_SUPPORT_PITCH})

# ---- sprinklers (with achieved-clearance diagnostics) --------------------------------
def services_below(x, y):
    res = {}
    for svc in SERVICES:
        for sg in svc["segs"]:
            b = sg["box"]
            if b[0] <= x <= b[2] and b[1] <= y <= b[3]:
                res[svc["service"]] = svc["z"][1]
    return res


heads = [("SPR-%03d" % (i + 1), x, y, "CEILING", DEFLECTOR, SOFFIT) for i, (x, y) in enumerate(CEIL_HEADS)]
heads += [("SPR-IA%02d" % (i + 1), x, INAISLE_Y, "IN-AISLE", INAISLE_DEFLECTOR, ROOF_UNDERSIDE)
          for i, x in enumerate(INAISLE_X)]
assert len(heads) == 104
for tag, x, y, kind, zdef, ztop in heads:
    prof = f.createIfcCircleProfileDef("AREA", None, f.createIfcAxis2Placement2D(P2(0, 0), None), HEAD_R)
    e = make("IfcFireSuppressionTerminal", "head-" + tag, tag, place((x, y, zdef)),
             [body_rep([extrusion(prof, ztop - zdef)])], PredefinedType="SPRINKLER")
    props = {"Tag": tag, "HeadType": kind, "DeflectorElevation": zdef, "KeepClearBelow": STANDOFF,
             "KeepClearBottom": zdef - STANDOFF, "X": x, "Y": y}
    below = services_below(x, y)
    for sname, top in below.items():
        props["ClearanceDeflectorToTop_" + sname.replace(" ", "")] = zdef - top
    props["ServicesPassingBelow"] = ",".join(sorted(below)) if below else "NONE"
    add_pset(e, "Pset_DCM_Sprinkler", props)

# ---- PDU psets with CHW clearance ----------------------------------------------------
chw_top = CHW["z"][1]
for p, e in PDU_ENT:
    best = None
    for sg in CHW["segs"]:
        b = sg["box"]
        dx = max(b[0] - (p["x0"] + p["w"]), p["x0"] - b[2], 0.0)
        dy = max(b[1] - (p["y0"] + p["d"]), p["y0"] - b[3], 0.0)
        dpl = math.hypot(dx, dy)
        best = dpl if best is None else min(best, dpl)
    add_pset(e, "Pset_DCM_PDU", {
        "Tag": p["tag"], "ServesRow": p["row"], "Tile": p["tile"], "Width": p["w"], "Depth": p["d"],
        "Height": PDU_H, "RatingKVA": 225.0, "FrontFacing": p["front"],
        "RotationDeg": 0.0 if p["front"] == "NORTH" else 180.0, "OriginX": p["x0"], "OriginY": p["y0"],
        "WorkingSpaceFront": 900.0, "DedicatedSpaceAbove": 1800.0,
        "DedicatedSpaceTop": PDU_H + 1800.0,
        "NearestCHWTopElevation": chw_top, "VerticalPDUTopToNearestCHWTop": PDU_H - chw_top,
        "PlanDistanceToNearestCHW": round(best, 1), "CHWInDedicatedSpace": False})

# ---- system psets: length split and tray/busway separation ---------------------------
min_sep = min(box_gap(a["box"], TRAY["z"], b["box"], BUS["z"]) for a in TRAY["segs"] for b in BUS["segs"])
for svc in SERVICES:
    L = sum(sg["L"] for sg in svc["segs"])
    add_pset(svc["system"], "Pset_DCM_ServiceSummary", {
        "Service": svc["service"], "Tag": svc["tag"], "SegmentCount": len(svc["segs"]),
        "CentrelineLengthTotal": L, "CentrelineLengthUnderFloor": L, "CentrelineLengthOverhead": 0.0,
        "LengthInClearBand_FFto2600": 0.0, "LengthAboveClearBand": 0.0, "LengthBelowFF": L,
        "Zone": "UNDERFLOOR", "ElevationBottom": svc["z"][0], "ElevationTop": svc["z"][1],
        "EntryX": svc["nodes"]["E"][0], "EntryY": svc["nodes"]["E"][1],
        "MinTrayBuswaySeparation": min_sep})
for sg in TRAY["segs"]:
    m = min(box_gap(sg["box"], TRAY["z"], b["box"], BUS["z"]) for b in BUS["segs"])
    add_pset(SEG_ENT[("CT-1", sg["i"])], "Pset_DCM_Separation", {"MinSeparationToBusway": m,
                                                                  "RequiredSeparation": 300.0})

f.createIfcRelContainedInSpatialStructure(guid("contain-storey"), None, None, None, CONTAINED, storey)

# =====================================================================================
# 5. WRITE
# =====================================================================================
f.header.file_name.time_stamp = "2026-07-27T00:00:00"     # deterministic output
f.header.file_name.name = os.path.basename(OUT_PATH)
os.makedirs(os.path.dirname(os.path.abspath(OUT_PATH)), exist_ok=True)

RECON = [
    ("A-101", "Tile grid 600 mm, origin SW internal corner; address = tile of SW corner",
     "Racks/CRAHs/PDUs set out from A-601 tile addresses (A=0, AA=26 lettering)"),
    ("A-101", "Structural grid 7050 / 7200 / 7200 both ways", "8 columns at 7050/14250/21450; C3 outside room (keyed note 1)"),
    ("A-101", "Room 27000 x 24000, notch 8400 x 8400", "Access floor outline L-shape"),
    ("A-101", "Row centrelines 3000 / 2935 / 2465 / 2935 / 12665 (24000)", "Rows A-D at 3000, 5935, 8400, 11335 (checked)"),
    ("A-101", "Cross aisle 1200 CLEAR, east edge common to all rows", "East edge 12600, west edge steps with bays"),
    ("A-101", "CRAH centres 8400 / 7800 / 8400, 900 to CRAH face", "Perimeter CRAHs 1200x900 at tiles B01/P01/AC01/AQ01"),
    ("A-101", "Row D 20400 overall; 27000 overall", "Rows set out by accumulation; cross-aisle east edge derived = 12600"),
    ("A-101", "Pitch class C: cold 1200 clear, hot 1800 clear", "Hot aisles 1800 as built from tiles; B/C cold aisle 1330 per tiles"),
    ("A-101", "Keyed note 2: west service strip carries trunks and risers", "All three trunks run in x < 1800"),
    ("A-601", "Cabinet types C2 600x1070, C1 600x1200, N2 800x1070, N1 800x1200, 42U, 2000 high", "Modelled as racks"),
    ("A-601", "CRAH perimeter 1200x900x2000; in-row 600x1070 (B,D) / 600x1200 (A,C)", "Modelled"),
    ("A-601", "PDU 762 x 813 x 1959, 900 working space", "Modelled; front flush with row front; nothing routed in working space"),
    ("A-601", "1U = 44.45, 42U = 1867, 2000 overall", "Rack height 2000"),
    ("A-602", "Containment roof 4 panels, 1530 wide, 55.5 thk, underside 2000; 4 end doors 60 x 2055.5",
     "Roof split at columns A1/B1 into 4 panels; doors inside the aisle at 1800-1860, 11140-11200, "
     "12600-12660, 20940-21000 (cross aisle kept 1200 clear)"),
    ("A-602", "CT-1 683x127; BW-1 128x147; CHW-1 OD 114.3", "Modelled section sizes"),
    ("A-602", "Finished floor 0, slab -600, panel 35, soffit +3050, min clear 2600, standoff 460", "Vertical datums used"),
    ("A-301", "Deflector plane 25.4 below soffit (3024.6), 460 keep clear -> 2564.6 < 2600",
     "No overhead zone: all services under floor; none above FF so headroom/standoff/obstruction rules are met"),
    ("A-301", "Top of under-floor tray 20 mm min below panel underside (-55)", "Tray/busway tops at -60"),
    ("A-301", "Columns FF to soffit 3050, hard obstruction at every elevation", "Columns 0..3050; routes clear of column plan footprints"),
    ("A-301", "In-aisle head deflector +1890 (110 below roof)", "10 in-aisle heads modelled hanging from roof soffit"),
    ("M-101", "Insulation 25 mm min, OD over insulation 168.3 for clash", "CHW body modelled at 168.3 OD"),
    ("M-101", "No piping in PDU dedicated space (NFPA 70 110.26(E))", "CHW under floor, plan-clear of all PDU footprints"),
    ("M-101", "In-row CRAH 914 service clearance", "Front clearance left free (nothing above floor)"),
    ("E-101", "Busway support at 1500 mm maximum", "Supports placed at <= %.0f c/c" % BUS_SUPPORT_PITCH),
    ("E-101", "300 mm clear between tray and busway on at least one axis", "Minimum achieved %.1f mm (plan)" % min_sep),
    ("E-101", "1800 mm dedicated space above each PDU; 900 working space", "No CHW above floor"),
    ("F-101", "94 ceiling + 10 in-aisle heads; grid 1250 / 2500 TYP", "104 heads modelled"),
    ("F-101", "Protection 20.9 m2/head, 4600 spacing, 2300 from wall", "Head layout as drawn (not redesigned)"),
    ("F-101", "1500 column keep-out", "Heads as drawn (relocations included)"),
    ("F-101", "In-aisle heads: deflector hangs from the roof soffit", "Head bodies span 1890..2000 under each roof panel"),
    ("A-602", "Under-floor pathway zone 545 (-600 to -55)", "All route bodies between -600 and -55"),
    ("A-301", "565 plenum, 20 clear under panel", "Tray/busway tops -60; CHW insulated top -395.85"),
    ("E-101", "Telecom tray 683 W x 127 H outside, 610 nominal ladder", "Modelled 683 x 127"),
    ("M-101", "Branches DN50 to in-row units, DN100 perimeter",
     "One DN100 main modelled incl. taps to CRAH-01..04; DN50 final connections through the floor not modelled "
     "(they would cut the access-floor solid); every CRAH within 2450 mm (3D) of the main"),
    ("A-601", "8.0 kW / 1363 kg per cabinet (design basis only)", "Recorded in Pset_DCM_Rack"),
    ("A-101", "800 distributor bays (heavy outline) N1/N2", "Modelled as 800 wide cabinets in their bays"),
]
with open(os.path.join(os.path.dirname(os.path.abspath(OUT_PATH)), "reconciliation.json"), "w") as fh:
    json.dump({"model": os.path.basename(OUT_PATH), "notes": [
        {"sheet": s, "note": n, "applied": a} for s, n, a in RECON],
        "service_lengths_mm": {s["tag"]: {"total": sum(g["L"] for g in s["segs"]),
                                          "under_floor": sum(g["L"] for g in s["segs"]), "overhead": 0.0}
                               for s in SERVICES}}, fh, indent=1)
f.write(OUT_PATH)
