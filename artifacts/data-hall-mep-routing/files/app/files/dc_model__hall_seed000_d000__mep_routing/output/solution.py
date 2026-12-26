"""Data hall hall_seed000_d000 - coordinated background + overhead MEP routing (IFC4).

Builds the room fit-out read off drawing set A-101/A-301/A-601/A-602/M-101/E-101/F-101
(rev 2, 2026-07-27) and routes telecom tray, busway and chilled water as straight
axis-aligned segments. All drawing values are literals below; nothing is read at run time.

Usage: python3 solution.py [out.ifc]
"""
import math
import os
import sys
import time

import ifcopenshell
import ifcopenshell.guid

OUT_PATH = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "model.ifc")

# ----------------------------------------------------------------------------
# Drawing literals (mm, origin = SW internal corner, +X east, +Y north, Z=0 = FF)
# ----------------------------------------------------------------------------
ROOM_X, ROOM_Y = 27000.0, 21000.0          # A-101 overall dims
TILE = 600.0                               # A-101 note 3
FF = 0.0                                   # A-602 finished floor
SLAB_TOP = -900.0                          # A-602 top of structural slab
PANEL = 35.0                               # A-602 access floor panel 35 THK
SOFFIT = 3600.0                            # A-602 ceiling slab soffit
MIN_CLEAR = 2600.0                         # A-602 minimum clear height
STANDOFF = 460.0                           # A-602 sprinkler standoff
DEFLECTOR = SOFFIT - 25.4                  # A-301: deflector plane 25.4 below soffit
INAISLE_DEFLECTOR = 1890.0                 # A-301 detail 3
CAB_H, CAB_D = 2000.0, 1200.0              # A-601 cabinet schedule
CAB_W = {"C1": 600.0, "N1": 800.0}         # A-601 cabinet type schedule
CRAH_H = 2000.0
PDU_W, PDU_D, PDU_H = 762.0, 813.0, 1959.0  # A-601 PDU schedule
COL = 600.0                                # column size (A-101 / F-101 plan)
COL_X = (8400.0, 16800.0, 25200.0)         # grid A, B, C
COL_Y = (8400.0, 16800.0)                  # grid 1, 2
ROOF_W, ROOF_T, ROOF_UNDER = 1400.0, 55.5, 2000.0   # A-602 containment schedule
DOOR_T, DOOR_H = 60.0, 2055.5
CROSS_AISLE_E = 11400.0                    # common east edge of cross aisle
ROW_WEST = 1800.0                          # first tile D (A=0)

# Rows: centreline y, front faces, bay sequence west->east (A-601), tiles
ROWS = [
    ("A", 3000.0, "SOUTH", "4C1 CU 3C1 N1 3C1 CU CA 6C1 SP CU 5C1", 22, "D05", "AF05"),
    ("B", 6000.0, "NORTH", "4C1 CU 5C1 2N1 CU CA 7C1 SP CU 5C1", 23, "D10", "AG10"),
    ("C", 8400.0, "SOUTH", "3C1 CU 6C1 2-600 CU CA N1 4C1 CU SP C1 2-600 3C1", 18, "D14", "AF14"),
    ("D", 11400.0, "NORTH", "4C1 CU 3C1 2N1 2C1 CU CA 7C1 SP CU 5C1", 23, "D19", "AG19"),
    ("E", 13800.0, "SOUTH", "4C1 CU 5C1 N1 C1 CU CA 6C1 SP CU 5C1", 22, "D23", "AF23"),
    ("F", 16800.0, "NORTH", "4C1 CU 5C1 2-600 CU CA 2N1 5C1 SP -600 CU 4C1", 20, "D28", "AG28"),
]
# Perimeter CRAHs: tiles B01, P01, AC01, AQ01; 1200 x 900, front north
PERIM_CRAH = [("CRAH-01", 600.0), ("CRAH-02", 9000.0), ("CRAH-03", 16800.0), ("CRAH-04", 25200.0)]
PERIM_W, PERIM_D = 1200.0, 900.0
# PDUs: (tag, row, SW x, front) - SW x read off E-101; y from front flush with row front face
PDUS = [("PDU-01", "A", 21000.0, "SOUTH"), ("PDU-02", "B", 21600.0, "NORTH"),
        ("PDU-03", "C", 21200.0, "SOUTH"), ("PDU-04", "D", 21600.0, "NORTH"),
        ("PDU-05", "E", 21000.0, "SOUTH"), ("PDU-06", "F", 22000.0, "NORTH")]
PDU_TILES = {"PDU-01": "AJ05", "PDU-02": "AK10", "PDU-03": "AJ14", "PDU-04": "AK19",
             "PDU-05": "AJ23", "PDU-06": "AK28"}
# Containment (A-602): aisle between rows; roof segments split at the cross aisle
CONTAINMENT = [("CAC-BC", "B/C", 6600.0, 7800.0), ("CAC-DE", "D/E", 12000.0, 13200.0)]
ROOF_SEGS = [(1800.0, 10200.0), (11400.0, 19800.0)]
DOORS_X = [(1740.0, 1800.0), (10200.0, 10260.0), (11340.0, 11400.0), (19800.0, 19860.0)]
INAISLE_X = [2295.0, 4765.0, 7235.0, 9705.0, 11895.0, 14365.0, 16835.0, 19305.0]
# Ceiling heads: 3000 grid from 1500; two relocated clear of columns (F-101)
RELOCATED = {(16500.0, 16500.0): (16440.0, 16500.0), (25500.0, 16500.0): (25500.0, 16440.0)}

# Services (E-101 / A-602 / M-101)
TRAY_W, TRAY_H = 683.0, 127.0
BUS_W, BUS_H = 128.0, 147.0
PIPE_OD, PIPE_OD_INS, INS_T = 114.3, 168.3, 25.4
ENTRY = (0.0, 9900.0)                      # M-101 / E-101 entries, 9900 from south wall

# ----------------------------------------------------------------------------
# Design margins (own choice, about 1-2 % inside each hard limit)
# ----------------------------------------------------------------------------
Z_BOT = MIN_CLEAR * 1.01                   # 2626 bottom of lower tier
Z_TOP_LIMIT = DEFLECTOR - STANDOFF * 1.02  # 3105.4 highest allowed top
REACH = 2500.0 * 0.98                      # 2450 max offset row/CRAH
COVER = 0.80 * 1.01                        # 80.8 % row coverage target
SEP = 300.0 * 1.02                         # 306 tray-busway clear
COL_CLR = 50.0                             # clear to columns
TIER_GAP = 25.0                            # clear between CHW jacket and tray/busway tier
PIPE_Z = Z_BOT + PIPE_OD_INS / 2.0         # CHW lower tier: jacket 2626.0..2794.3
TB_BOT = PIPE_Z + PIPE_OD_INS / 2.0 + TIER_GAP   # tray/busway upper tier bottom 2819.3
CRAH_H_REACH = math.sqrt(REACH ** 2 - (PIPE_Z - CRAH_H / 2.0) ** 2)  # plan reach so 3D <= 2450


def tile_letters(i):
    s = ""
    i += 1
    while i > 0:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def tile_addr(x, y):
    return "%s%02d" % (tile_letters(int(math.floor(x / TILE + 1e-9))), int(math.floor(y / TILE + 1e-9)) + 1)


def layout_rows():
    racks, crahs, extents = [], [], {}
    for row, yc, face, seq, qty, t0, t1 in ROWS:
        x = ROW_WEST
        n = 0
        ncu = 0
        cabs = []
        for term in seq.split():
            if term == "CA":
                x = CROSS_AISLE_E
                continue
            if term.startswith("-") or "-" in term:
                cnt, w = term.split("-")
                x += (int(cnt) if cnt else 1) * float(w)
                continue
            if term == "SP":
                x += 600.0
                continue
            if term == "CU":
                ncu += 1
                crahs.append(dict(tag="CRAH-%s%02d" % (row, ncu), row=row, x0=x, y0=yc - CAB_D / 2,
                                  w=600.0, d=CAB_D, face=face, kind="INROW"))
                x += 600.0
                continue
            cnt = 1
            typ = term
            if term[0].isdigit():
                cnt, typ = int(term[0]), term[1:]
            for _ in range(cnt):
                n += 1
                w = CAB_W[typ]
                cabs.append(dict(tag="RACK-%s%02d" % (row, n), row=row, x0=x, y0=yc - CAB_D / 2,
                                 w=w, d=CAB_D, face=face, typ=typ))
                x += w
        assert n == qty, (row, n, qty)
        assert tile_addr(cabs[0]["x0"], cabs[0]["y0"]) == t0, (row, tile_addr(cabs[0]["x0"], cabs[0]["y0"]))
        assert tile_addr(cabs[-1]["x0"], cabs[-1]["y0"]) == t1, (row, tile_addr(cabs[-1]["x0"], cabs[-1]["y0"]))
        assert ncu == 3
        extents[row] = (cabs[0]["x0"], cabs[-1]["x0"] + cabs[-1]["w"], yc)
        racks += cabs
    for tag, x0 in PERIM_CRAH:
        crahs.append(dict(tag=tag, row="PERIMETER", x0=x0, y0=0.0, w=PERIM_W, d=PERIM_D, face="NORTH",
                          kind="PERIMETER"))
    return racks, crahs, extents


RACKS, CRAHS, EXTENTS = layout_rows()
ROWY = {r[0]: r[1] for r in ROWS}
ROWFACE = {r[0]: r[2] for r in ROWS}


def pdu_list():
    out = []
    for tag, row, x0, face in PDUS:
        yc = ROWY[row]
        if face == "SOUTH":
            y0 = yc - CAB_D / 2            # front flush with row south face
        else:
            y0 = yc + CAB_D / 2 - PDU_D    # front flush with row north face
        assert tile_addr(x0, y0) == PDU_TILES[tag], (tag, tile_addr(x0, y0))
        out.append(dict(tag=tag, row=row, x0=x0, y0=y0, w=PDU_W, d=PDU_D, face=face))
    return out


PDU_LIST = pdu_list()


def need_end(rows, x_start=ROW_WEST):
    """x where a branch starting at/west of the row start must end to cover COVER of each row."""
    e = 0.0
    for r in rows:
        x0, x1, _ = EXTENTS[r]
        e = max(e, max(x_start, x0) + COVER * (x1 - x0))
    return math.ceil(e)


def need_start(rows, x_end):
    s = 1e9
    for r in rows:
        x0, x1, _ = EXTENTS[r]
        s = min(s, min(x_end, x1) - COVER * (x1 - x0))
    return math.floor(s)


# ----------------------------------------------------------------------------
# Route geometry. Each piece = dict(kind, axis, a0, a1, c1, c2, w, h) ;
# boxes meet face to face (butt joints), no overlap inside a run.
# ----------------------------------------------------------------------------
def xbox(x0, x1, y, w, zb, h):
    return dict(axis="X", p0=(x0, y, zb + h / 2), L=x1 - x0, w=w, h=h)


def ybox(y0, y1, x, w, zb, h):
    return dict(axis="Y", p0=(x, y0, zb + h / 2), L=y1 - y0, w=w, h=h)


def design():
    t = BUS_W / 2.0
    T = TRAY_W / 2.0
    tray, bus, chw = [], [], []
    # ---- telecom tray: comb, spine at x=2141.5 (west end of rows), branches east ----
    xT = ROW_WEST + T                            # tray spine: branch west ends land on the row start
    yT2 = ENTRY[1] + (T + t + SEP) / 2.0         # tray entry run (serves C, D)
    yB_entry = ENTRY[1] - (T + t + SEP) / 2.0    # busway entry stub
    yT1 = ROWY["A"] + REACH                      # serves A, B
    yB1 = yT1 - (T + t + SEP)                    # busway south run below T1 (serves A, B)
    yT3 = ROWY["F"] - REACH                      # serves E, F
    yB3 = yT3 + (T + t + SEP)                    # busway north branch above T3 (serves E, F)
    eT1 = need_end("AB")
    eT2 = need_end("CD")
    eT3 = need_end("EF")
    tray.append(xbox(xT - T, eT1, yT1, TRAY_W, TB_BOT, TRAY_H))           # T1 (owns SW corner)
    tray.append(ybox(yT1 + T, yT2 - T, xT, TRAY_W, TB_BOT, TRAY_H))        # spine south
    tray.append(xbox(ENTRY[0], eT2, yT2, TRAY_W, TB_BOT, TRAY_H))          # T2 from entry (through)
    tray.append(ybox(yT2 + T, yT3 - T, xT, TRAY_W, TB_BOT, TRAY_H))        # spine north
    tray.append(xbox(xT - T, eT3, yT3, TRAY_W, TB_BOT, TRAY_H))            # T3 (owns NW corner)
    # ---- busway: circumnavigates the tray (west strip -> south run -> east spine) ----
    xW = xT - T - SEP - t                         # strip centreline (west of tray spine)
    xB = max(COL_X[1] + COL / 2 + COL_CLR + t,   # east spine clear of column grid B
             max(eT1, eT2, eT3) + SEP + t)
    # B2 lies inside the tray spine's y-span: its west end must stay SEP clear of the tray spine
    xB = max(xB, xT + T + SEP - t + max(EXTENTS[k][1] - EXTENTS[k][0] for k in "CD") * COVER)
    xB = math.ceil(xB) + 1.0                      # +1 mm absorbs floor() in need_start
    sB2 = need_start("CD", xB + t)
    sB3 = need_start("EF", xB + t)
    yB2 = min(yT2 - (T + t + SEP), ROWY["D"] - REACH + 300.0)
    yB2 = max(yB2, COL_Y[0] + COL / 2 + COL_CLR + t)
    assert sB2 >= xT + T + SEP and yB2 + t + SEP <= yT2 - T
    bus.append(xbox(ENTRY[0], xW + t, yB_entry, BUS_W, TB_BOT, BUS_H))     # entry stub (owns corner)
    bus.append(ybox(yB1 - t, yB_entry - t, xW, BUS_W, TB_BOT, BUS_H))       # west strip (owns SW corner)
    bus.append(xbox(xW + t, xB + t, yB1, BUS_W, TB_BOT, BUS_H))            # B1 (owns SE corner)
    bus.append(ybox(yB1 + t, yB2 - t, xB, BUS_W, TB_BOT, BUS_H))           # east spine lower
    bus.append(xbox(sB2, xB + t, yB2, BUS_W, TB_BOT, BUS_H))               # B2 (through junction)
    bus.append(ybox(yB2 + t, yB3 - t, xB, BUS_W, TB_BOT, BUS_H))           # east spine upper
    bus.append(xbox(sB3, xB + t, yB3, BUS_W, TB_BOT, BUS_H))               # B3 (owns NE corner)
    # ---- chilled water (lower tier): comb, spine at x=1857.15 ----
    r = PIPE_OD / 2.0
    ri = PIPE_OD_INS / 2.0
    xC = ROW_WEST + r                            # CHW spine: header west ends land on the row start
    # south main: serves row A, its in-row units and the perimeter CRAH gallery
    H = CRAH_H_REACH
    best = None
    pdu1_y0 = min(p["y0"] for p in PDU_LIST if p["tag"] == "PDU-01")
    for ym in range(500, int(pdu1_y0 - ri - COL_CLR) + 1):
        dy = ym - (PERIM_D / 2.0)
        if abs(dy) > H or abs(ROWY["A"] - ym) > min(H, REACH):
            continue
        xe = max(PERIM_CRAH[-1][1] + PERIM_W / 2.0 - math.sqrt(H ** 2 - dy ** 2), need_end("A"))
        cost = xe - ym
        if best is None or cost < best[0]:
            best = (cost, ym, xe)
    _, yM, eM = best
    eM = math.ceil(eM)
    yBC = (ROWY["B"] + ROWY["C"]) / 2.0
    yDE = (ROWY["D"] + ROWY["E"]) / 2.0
    eBC = need_end("BC")
    eDE = need_end("DE")
    for row, yy, ee in (("B", yBC, eBC), ("C", yBC, eBC), ("D", yDE, eDE), ("E", yDE, eDE)):
        for c in CRAHS:
            if c["row"] == row:
                cx, cy = c["x0"] + c["w"] / 2, c["y0"] + c["d"] / 2
                assert math.hypot(max(0.0, cx - ee), cy - yy) <= H, c["tag"]
    eF = need_end("F")
    yF = None
    for yy in range(int(ROWY["F"] - min(H, REACH)), int(COL_Y[1] - COL / 2 - ri - COL_CLR) + 1):
        ok = True
        for c in CRAHS:
            if c["row"] == "F":
                cx, cy = c["x0"] + c["w"] / 2, c["y0"] + c["d"] / 2
                if math.hypot(max(0.0, cx - eF), cy - yy) > H:
                    ok = False
        if ok:
            yF = yy
            break
    chw.append(xbox(xC - r, eM, yM, PIPE_OD, PIPE_Z - r, PIPE_OD))          # main (owns SW corner)
    chw.append(ybox(yM + r, yBC - r, xC, PIPE_OD, PIPE_Z - r, PIPE_OD))
    chw.append(xbox(xC - r, eBC, yBC, PIPE_OD, PIPE_Z - r, PIPE_OD))        # B/C header (through)
    chw.append(ybox(yBC + r, yDE - r, xC, PIPE_OD, PIPE_Z - r, PIPE_OD))    # spine incl. entry tee
    chw.append(xbox(ENTRY[0], xC - r, ENTRY[1], PIPE_OD, PIPE_Z - r, PIPE_OD))  # entry stub
    chw.append(xbox(xC - r, eDE, yDE, PIPE_OD, PIPE_Z - r, PIPE_OD))        # D/E header (through)
    chw.append(ybox(yDE + r, yF - r, xC, PIPE_OD, PIPE_Z - r, PIPE_OD))
    chw.append(xbox(xC - r, eF, yF, PIPE_OD, PIPE_Z - r, PIPE_OD))          # F header (owns NW corner)
    return tray, bus, chw


TRAY, BUS, CHW = design()
# tier limits (headroom / sprinkler standoff with own margins)
assert PIPE_Z - PIPE_OD_INS / 2.0 >= Z_BOT - 1e-6
assert TB_BOT >= Z_BOT and TB_BOT + max(TRAY_H, BUS_H) <= Z_TOP_LIMIT

# ----------------------------------------------------------------------------
# IFC writer
# ----------------------------------------------------------------------------
f = ifcopenshell.file(schema="IFC4")
_gid = [0]


def guid():
    # deterministic GlobalIds
    _gid[0] += 1
    import uuid
    return ifcopenshell.guid.compress(uuid.uuid5(uuid.NAMESPACE_URL, "dcm-hall_seed000_d000-%d" % _gid[0]).hex)


def P3(x, y, z):
    return f.createIfcCartesianPoint((float(x), float(y), float(z)))


def P2(x, y):
    return f.createIfcCartesianPoint((float(x), float(y)))


def D3(x, y, z):
    return f.createIfcDirection((float(x), float(y), float(z)))


def A2P3(p, axis=None, ref=None):
    return f.createIfcAxis2Placement3D(P3(*p), D3(*axis) if axis else None, D3(*ref) if ref else None)


owner = None
person = f.createIfcPerson(None, "MEP", "Coordinator", None, None, None, None, None)
org = f.createIfcOrganization(None, "MDC-2026-014", None, None, None)
pao = f.createIfcPersonAndOrganization(person, org, None)
app = f.createIfcApplication(org, "1.0", "dcm-routing-script", "dcm-routing")
owner = f.createIfcOwnerHistory(pao, app, None, "NOCHANGE", None, None, None, 1798156800)

units = f.createIfcUnitAssignment([
    f.createIfcSIUnit(None, "LENGTHUNIT", "MILLI", "METRE"),
    f.createIfcSIUnit(None, "AREAUNIT", None, "SQUARE_METRE"),
    f.createIfcSIUnit(None, "VOLUMEUNIT", None, "CUBIC_METRE"),
    f.createIfcSIUnit(None, "PLANEANGLEUNIT", None, "RADIAN"),
])
ctx = f.createIfcGeometricRepresentationContext(None, "Model", 3, 1.0e-5, A2P3((0, 0, 0)),
                                                f.createIfcDirection((0.0, 1.0)))
body_ctx = f.createIfcGeometricRepresentationSubContext("Body", "Model", None, None, None, None, ctx,
                                                        None, "MODEL_VIEW", None)
project = f.createIfcProject(guid(), owner, "Meridian Data Center Phase 1", "MDC-2026-014", None, None,
                             None, [ctx], units)
site_pl = f.createIfcLocalPlacement(None, A2P3((0, 0, 0)))
site = f.createIfcSite(guid(), owner, "Site", None, None, site_pl, None, None, "ELEMENT", None, None,
                       None, None, None)
bldg_pl = f.createIfcLocalPlacement(site_pl, A2P3((0, 0, 0)))
bldg = f.createIfcBuilding(guid(), owner, "Meridian Data Center", None, None, bldg_pl, None, None,
                           "ELEMENT", None, None, None)
st_pl = f.createIfcLocalPlacement(bldg_pl, A2P3((0, 0, 0)))
storey = f.createIfcBuildingStorey(guid(), owner, "Data Hall 1", None, None, st_pl, None, None,
                                   "ELEMENT", 0.0)
f.createIfcRelAggregates(guid(), owner, None, None, project, [site])
f.createIfcRelAggregates(guid(), owner, None, None, site, [bldg])
f.createIfcRelAggregates(guid(), owner, None, None, bldg, [storey])

CONTAINED = []


def shape(items):
    rep = f.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", items)
    return f.createIfcProductDefinitionShape(None, None, [rep])


def rect_solid(w, d, h, cx=None, cy=None):
    """rectangle w x d in local XY, spanning 0..w, 0..d (or centred on cx, cy), extruded +Z by h."""
    cx = w / 2.0 if cx is None else cx
    cy = d / 2.0 if cy is None else cy
    prof = f.createIfcRectangleProfileDef("AREA", None, f.createIfcAxis2Placement2D(P2(cx, cy), None),
                                          float(w), float(d))
    return f.createIfcExtrudedAreaSolid(prof, A2P3((0, 0, 0)), D3(0, 0, 1), float(h))


def circle_solid(r, h):
    prof = f.createIfcCircleProfileDef("AREA", None, f.createIfcAxis2Placement2D(P2(0, 0), None), float(r))
    return f.createIfcExtrudedAreaSolid(prof, A2P3((0, 0, 0)), D3(0, 0, 1), float(h))


FACE_REF = {"NORTH": (1, 0, 0), "SOUTH": (-1, 0, 0), "EAST": (0, -1, 0), "WEST": (0, 1, 0)}
FACE_DEG = {"NORTH": 0.0, "SOUTH": 180.0, "EAST": -90.0, "WEST": 90.0}


def footprint_placement(x0, y0, w, d, z, face):
    """Local +Y = front. Geometry spans local 0..w, 0..d; rotation is about the footprint centre,
    so the placement origin is the footprint corner that maps to local (0,0)."""
    cx, cy = x0 + w / 2.0, y0 + d / 2.0
    rx, ry, _ = FACE_REF[face]
    # local (u,v) -> world = origin + u*X + v*Y ; X=(rx,ry), Y=(-ry,rx)
    ox = cx - (w / 2.0) * rx - (d / 2.0) * (-ry)
    oy = cy - (w / 2.0) * ry - (d / 2.0) * rx
    return f.createIfcLocalPlacement(st_pl, A2P3((ox, oy, z), (0, 0, 1), (rx, ry, 0)))


def pset(elem, name, props):
    vals = []
    for k, v in props.items():
        if isinstance(v, bool):
            nv = f.create_entity("IfcBoolean", v)
        elif isinstance(v, int):
            nv = f.create_entity("IfcInteger", v)
        elif isinstance(v, float):
            nv = f.create_entity("IfcReal", v)
        else:
            nv = f.create_entity("IfcLabel", str(v))
        vals.append(f.createIfcPropertySingleValue(k, None, nv, None))
    ps = f.createIfcPropertySet(guid(), owner, name, None, vals)
    f.createIfcRelDefinesByProperties(guid(), owner, None, None, [elem], ps)


def add(cls, name, placement, rep, ptype=None, otype=None, tag=None, desc=None):
    kw = dict(GlobalId=guid(), OwnerHistory=owner, Name=name, Description=desc, ObjectType=otype,
              ObjectPlacement=placement, Representation=rep)
    e = f.create_entity(cls, **kw)
    if tag is not None and hasattr(e, "Tag"):
        e.Tag = tag
    if ptype is not None:
        e.PredefinedType = ptype
    CONTAINED.append(e)
    return e


# ---- access floor ----
af = add("IfcSlab", "Access floor", f.createIfcLocalPlacement(st_pl, A2P3((0, 0, -PANEL))),
         shape([rect_solid(ROOM_X, ROOM_Y, PANEL)]), "FLOOR", None, "AF-1",
         "35 mm access floor panel, top at +/-0 (A-301 note 6)")
pset(af, "Pset_DCM_AccessFloor", {"PanelThicknessMm": PANEL, "TopElevationMm": FF, "TileGridMm": TILE,
                                  "PlenumClearMm": 865.0, "StructuralSlabTopMm": SLAB_TOP,
                                  "RoomXmm": ROOM_X, "RoomYmm": ROOM_Y})

# ---- columns ----
for gi, cx in zip("ABC", COL_X):
    for gj, cy in zip("12", COL_Y):
        c = add("IfcColumn", "COL-%s%s" % (gi, gj),
                f.createIfcLocalPlacement(st_pl, A2P3((cx - COL / 2, cy - COL / 2, FF))),
                shape([rect_solid(COL, COL, SOFFIT - FF)]), "COLUMN", None, "COL-%s%s" % (gi, gj))
        pset(c, "Pset_DCM_Column", {"Grid": "%s/%s" % (gi, gj), "CentreXmm": cx, "CentreYmm": cy,
                                    "SizeMm": COL, "BaseElevationMm": FF, "TopElevationMm": SOFFIT,
                                    "HardObstruction": True})

# ---- racks ----
for r in RACKS:
    e = add("IfcFurniture", r["tag"], footprint_placement(r["x0"], r["y0"], r["w"], r["d"], FF, r["face"]),
            shape([rect_solid(r["w"], r["d"], CAB_H)]), "USERDEFINED", "Rack", r["tag"])
    pset(e, "Pset_DCM_Rack", {"Tag": r["tag"], "Row": r["row"], "CabinetType": r["typ"],
                              "TileAddress": tile_addr(r["x0"], r["y0"]), "FrontFaces": r["face"],
                              "RotationDeg": FACE_DEG[r["face"]], "WidthMm": r["w"], "DepthMm": r["d"],
                              "HeightMm": CAB_H, "RU": 42, "kWPerCabinet": 8.0, "LoadKg": 1363.0,
                              "FootprintMinXmm": r["x0"], "FootprintMinYmm": r["y0"]})

# ---- CRAHs ----
for c in CRAHS:
    e = add("IfcUnitaryEquipment", c["tag"], footprint_placement(c["x0"], c["y0"], c["w"], c["d"], FF, c["face"]),
            shape([rect_solid(c["w"], c["d"], CRAH_H)]), "USERDEFINED", "CRAH", c["tag"])
    perim = c["kind"] == "PERIMETER"
    pset(e, "Pset_DCM_CRAH", {"Tag": c["tag"], "Placement": "PERIMETER" if perim else "IN ROW " + c["row"],
                              "TileAddress": tile_addr(c["x0"], c["y0"]), "FrontFaces": c["face"],
                              "RotationDeg": FACE_DEG[c["face"]], "WidthMm": c["w"], "DepthMm": c["d"],
                              "HeightMm": CRAH_H, "CapacityKW": 100.0 if perim else 50.0,
                              "AirflowM3h": 20000.0 if perim else 9000.0,
                              "Service": "CHILLED WATER, DN100" if perim else "CHILLED WATER, DN50"})

# ---- PDUs ----
for p in PDU_LIST:
    e = add("IfcElectricDistributionBoard", p["tag"],
            footprint_placement(p["x0"], p["y0"], p["w"], p["d"], FF, p["face"]),
            shape([rect_solid(p["w"], p["d"], PDU_H)]), "USERDEFINED", "PDU", p["tag"])
    pset(e, "Pset_DCM_PDU", {"Tag": p["tag"], "ServesRow": p["row"], "TileAddress": PDU_TILES[p["tag"]],
                             "FrontFaces": p["face"], "RotationDeg": FACE_DEG[p["face"]], "WidthMm": PDU_W,
                             "DepthMm": PDU_D, "HeightMm": PDU_H, "RatingKVA": 225.0,
                             "WorkingSpaceFrontMm": 900.0, "DedicatedSpaceAboveMm": 1800.0})

# ---- containment ----
for tag, rows, ya, yb in CONTAINMENT:
    ym = (ya + yb) / 2.0
    for i, (xa, xb) in enumerate(ROOF_SEGS):
        e = add("IfcBuildingElementProxy", "%s-ROOF-%d" % (tag, i + 1),
                f.createIfcLocalPlacement(st_pl, A2P3((xa, ym - ROOF_W / 2, ROOF_UNDER))),
                shape([rect_solid(xb - xa, ROOF_W, ROOF_T)]), "USERDEFINED", "Containment Roof",
                "%s-R%d" % (tag, i + 1))
        pset(e, "Pset_DCM_Containment", {"Tag": tag, "Part": "ROOF", "ContainsRows": rows,
                                         "RoofWidthMm": ROOF_W, "RoofThicknessMm": ROOF_T,
                                         "RoofUndersideMm": ROOF_UNDER, "FixedObstructionWiderThan1200": True})
    for i, (xa, xb) in enumerate(DOORS_X):
        e = add("IfcBuildingElementProxy", "%s-DOOR-%d" % (tag, i + 1),
                f.createIfcLocalPlacement(st_pl, A2P3((xa, ym - ROOF_W / 2, FF))),
                shape([rect_solid(xb - xa, ROOF_W, DOOR_H)]), "USERDEFINED", "Containment Door",
                "%s-D%d" % (tag, i + 1))
        pset(e, "Pset_DCM_Containment", {"Tag": tag, "Part": "END DOOR", "ContainsRows": rows,
                                         "DoorThicknessMm": DOOR_T, "DoorHeightMm": DOOR_H})

# ---- sprinkler heads ----
HEAD_R = 25.0
heads = []
for j in range(7):
    for i in range(9):
        p = (1500.0 + 3000.0 * i, 1500.0 + 3000.0 * j)
        heads.append(("CEILING",) + RELOCATED.get(p, p) + (p in RELOCATED,))
for _, _, ya, yb in CONTAINMENT:
    for x in INAISLE_X:
        heads.append(("IN-AISLE", x, (ya + yb) / 2.0, False))
n_c = 0
n_a = 0
for kind, x, y, reloc in heads:
    if kind == "CEILING":
        n_c += 1
        tag = "SPK-C%02d" % n_c
        z0, h = DEFLECTOR, SOFFIT - DEFLECTOR
    else:
        n_a += 1
        tag = "SPK-A%02d" % n_a
        z0, h = INAISLE_DEFLECTOR, ROOF_UNDER - INAISLE_DEFLECTOR
    e = add("IfcFireSuppressionTerminal", tag, f.createIfcLocalPlacement(st_pl, A2P3((x, y, z0))),
            shape([circle_solid(HEAD_R, h)]), "SPRINKLER", None, tag)
    pset(e, "Pset_DCM_Sprinkler", {"Tag": tag, "HeadType": "PENDENT " + kind, "DeflectorElevationMm": z0,
                                   "KeepClearBelowMm": STANDOFF, "Relocated": bool(reloc),
                                   "Xmm": x, "Ymm": y})
assert n_c == 63 and n_a == 16

# ---- services ----
SERVICES = [
    ("TELECOM", "CT-1", TRAY, "IfcCableCarrierSegment", "CABLETRAYSEGMENT", "Cable Tray", "DATA"),
    ("POWER", "BW-1", BUS, "IfcCableSegment", "BUSBARSEGMENT", "Busway", "ELECTRICAL"),
    ("CHILLED WATER", "CHW-1", CHW, "IfcPipeSegment", "RIGIDSEGMENT", "Chilled Water Pipe", "CHILLEDWATER"),
]
AXIS = {"X": ((1, 0, 0), (0, 1, 0)), "Y": ((0, 1, 0), (-1, 0, 0))}
for svc, code, pieces, cls, ptype, otype, systype in SERVICES:
    members = []
    for k, pc in enumerate(pieces):
        ax, ref = AXIS[pc["axis"]]
        pl = f.createIfcLocalPlacement(st_pl, A2P3(pc["p0"], ax, ref))
        if cls == "IfcPipeSegment":
            prof = f.createIfcCircleProfileDef("AREA", None, f.createIfcAxis2Placement2D(P2(0, 0), None),
                                               PIPE_OD / 2.0)
        else:
            prof = f.createIfcRectangleProfileDef("AREA", None, f.createIfcAxis2Placement2D(P2(0, 0), None),
                                                  float(pc["w"]), float(pc["h"]))
        solid = f.createIfcExtrudedAreaSolid(prof, A2P3((0, 0, 0)), D3(0, 0, 1), float(pc["L"]))
        name = "%s-S%02d" % (code, k + 1)
        e = add(cls, name, pl, shape([solid]), ptype, otype, name)
        x, y, z = pc["p0"]
        if pc["axis"] == "X":
            xe, ye = x + pc["L"], y
        else:
            xe, ye = x, y + pc["L"]
        props = {"Service": svc, "SectionTag": code, "SegmentIndex": k + 1, "Axis": pc["axis"],
                 "Tier": "UPPER" if cls == "IfcPipeSegment" else "LOWER", "Zone": "OVERHEAD",
                 "CentrelineElevationMm": float(z), "BottomElevationMm": float(z - pc["h"] / 2.0),
                 "TopElevationMm": float(z + pc["h"] / 2.0), "LengthMm": float(pc["L"]),
                 "StartXmm": float(x), "StartYmm": float(y), "EndXmm": float(xe), "EndYmm": float(ye)}
        if cls == "IfcPipeSegment":
            props.update({"NominalSize": "DN100", "OuterDiameterMm": PIPE_OD, "InsulationThicknessMm": INS_T,
                          "InsulatedOuterDiameterMm": PIPE_OD_INS,
                          "InsulatedBottomElevationMm": float(z - PIPE_OD_INS / 2.0),
                          "InsulatedTopElevationMm": float(z + PIPE_OD_INS / 2.0)})
        else:
            props.update({"WidthMm": float(pc["w"]), "HeightMm": float(pc["h"])})
        pset(e, "Pset_DCM_Route", props)
        members.append(e)
    system = f.createIfcDistributionSystem(guid(), owner, "%s %s" % (code, svc), None, None, None, systype)
    f.createIfcRelAssignsToGroup(guid(), owner, None, None, members, None, system)
    f.createIfcRelServicesBuildings(guid(), owner, None, None, system, [bldg])
    pset(system, "Pset_DCM_Service", {"Service": svc, "SectionTag": code, "EntryXmm": ENTRY[0],
                                      "EntryYmm": ENTRY[1], "SegmentCount": len(members)})

f.createIfcRelContainedInSpatialStructure(guid(), owner, None, None, CONTAINED, storey)

if __name__ == "__main__":
    t0 = time.time()
    os.makedirs(os.path.dirname(os.path.abspath(OUT_PATH)) or ".", exist_ok=True)
    try:  # fixed header so repeated runs are byte-identical
        f.header.file_name.name = "model.ifc"
        f.header.file_name.time_stamp = "2026-07-27T00:00:00"
        f.header.file_name.author = ("MEP coordinator",)
        f.header.file_name.organization = ("MDC-2026-014",)
    except Exception:
        pass
    f.write(OUT_PATH)
    print("wrote %s: %d products in %.1fs" % (OUT_PATH, len(CONTAINED), time.time() - t0))
