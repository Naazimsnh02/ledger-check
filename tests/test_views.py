"""views.py: close-up tiles, and the note on a page that was scaled down."""
import asyncio
import base64
import io
import json
import os
import re
import unittest
from unittest import mock

import pypdf
from PIL import Image, ImageDraw

import documents
import sources
import taskbridge
import views

os.environ.setdefault("TASK_RELAY_URL", "http://127.0.0.1:9")  # never called
import task_mcp  # pylint: disable=g-import-not-at-top

try:
  from tests import test_engine_claude as engine
except ImportError:
  engine = None

REGION = re.compile(r'region "([\d.,]+)"')


def picture(width, height, mode="L", draw=None, kind="PNG"):
  image = Image.new(mode, (width, height), "white")
  if draw:
    draw(ImageDraw.Draw(image))
  out = io.BytesIO()
  image.save(out, kind)
  return out.getvalue()


def sheet(wide, high, content=b"0 0 10 10 re f"):
  """A one-page PDF of this many inches with drawn content."""
  writer = pypdf.PdfWriter()
  page = writer.add_blank_page(wide * 72, high * 72)
  stream = pypdf.generic.StreamObject()
  stream.set_data(content)
  page[pypdf.generic.NameObject("/Contents")] = writer._add_object(stream)  # pylint: disable=protected-access
  out = io.BytesIO()
  writer.write(out)
  return out.getvalue()


def scan(width, height, dpi):
  """A PDF page that is one picture."""
  out = io.BytesIO()
  Image.new("L", (width, height), 200).save(out, "PDF", resolution=dpi)
  return out.getvalue()


def boxes(tiles):
  return [tuple(map(float, REGION.search(t.text)[1].split(","))) for t in tiles]


def size(tile):
  return Image.open(io.BytesIO(tile.image)).size


def shape(text):
  match = re.search(r"(\d+) columns? x (\d+) rows?", text)
  return int(match[1]), int(match[2])


class Grid(unittest.TestCase):

  def test_images(self):
    for width, height, want in ((800, 600, (1, 1)), (1700, 1100, (1, 1)),
                                (3000, 2000, (2, 2)), (6800, 4400, (5, 3))):
      text, tiles, _ = views.view_tiles("a.png", picture(width, height))
      self.assertEqual(shape(text), want, (width, height))
      for tile in tiles:
        self.assertLessEqual(max(size(tile)), views.MAX_EDGE)

  def test_tiles_keep_about_native_resolution(self):
    for length in range(100, 30_000, 97):
      count = views._split(length)  # pylint: disable=protected-access
      a, b = views.spread(0, length, count)[0]
      self.assertLessEqual(b - a, views.MAX_EDGE * views.TILE_SQUEEZE + 1e-6)
      if count > 1:  # one fewer would be too coarse
        a, b = views.spread(0, length, count - 1)[0]
        self.assertGreater(b - a, views.MAX_EDGE * views.TILE_SQUEEZE - 1e-6)

  def test_pdfs(self):
    for data, want in ((sheet(8, 5), (1, 1)), (sheet(8.5, 11), (1, 2)),
                       (sheet(34, 22), (5, 3)), (sheet(48, 36), (6, 5)),
                       # scans: by their own pixels, whatever the page's size
                       (scan(3000, 2000, 72), (2, 2)), (scan(3300, 2550, 300), (3, 2))):
      text, _, _ = views.view_tiles("a.pdf", data)
      self.assertEqual(shape(text), want, text)

  def test_asked_for(self):
    text, tiles, _ = views.view_tiles("a.png", picture(1200, 900), tiles="3x2")
    self.assertEqual((shape(text), len(tiles)), ((3, 2), 6))
    for bad in ("3", "0x2", "99x1", "axb"):
      with self.assertRaisesRegex(ValueError, "columns x rows"):
        views.view_tiles("a.png", picture(90, 90), tiles=bad)


class Bounds(unittest.TestCase):

  def test_overlap(self):
    for count in range(2, views.MAX_GRID + 1):
      spans = views.spread(0.1, 0.9, count)
      self.assertEqual((spans[0][0], spans[-1][1]), (0.1, 0.9))
      for (a, b), (c, d) in zip(spans, spans[1:]):
        self.assertAlmostEqual((b - c) / (b - a), views.OVERLAP)
        self.assertAlmostEqual(b - a, d - c)

  def test_no_gaps_and_the_pictures_match_the_bounds(self):
    source = Image.merge("RGB", (
        Image.linear_gradient("L").rotate(90).resize((4000, 3000)),
        Image.linear_gradient("L").resize((4000, 3000)), Image.new("L", (4000, 3000))))
    out = io.BytesIO()
    source.save(out, "PNG")
    _, tiles, more = views.view_tiles("a.png", out.getvalue())
    self.assertEqual(more, "")
    parts = boxes(tiles)
    n = 200
    for i in range(n + 1):
      for j in range(n + 1):
        x, y = i / n, j / n
        self.assertTrue(any(a <= x <= c and b <= y <= d for a, b, c, d in parts), (x, y))
    for tile, (a, b, c, d) in zip(tiles, parts):
      got = Image.open(io.BytesIO(tile.image)).convert("RGB")
      mid = got.getpixel((got.width // 2, got.height // 2))
      want = source.getpixel((int((a + c) * 2000), int((b + d) * 1500)))
      self.assertTrue(all(abs(p - q) <= 3 for p, q in zip(mid, want)), (mid, want))

  def test_a_mark_on_a_boundary_is_whole_in_a_pdf_tile(self):
    # 0.4 in square centred on the sheet, where 2 x 2 tiles meet
    data = sheet(16, 12, b"561.6 417.6 28.8 28.8 re f")
    _, tiles, _ = views.view_tiles("a.pdf", data, tiles="2x2")
    for tile in tiles:
      got = Image.open(io.BytesIO(tile.image)).convert("L")
      dpi = int(re.search(r"at (\d+) dpi", tile.text)[1])
      dark = sum(got.histogram()[:128])
      self.assertAlmostEqual(dark, (0.4 * dpi) ** 2, delta=dark * 0.05)

  def test_region(self):
    data = picture(6800, 4400)
    text, tiles, more = views.view_tiles("a.png", data, region="0.5,0.5,1,1")
    self.assertEqual((shape(text), more), ((3, 2), ""))
    self.assertIn("Region 0.5,0.5,1,1 in 6 close-up tiles", text)
    parts = boxes(tiles)
    self.assertEqual((min(p[0] for p in parts), min(p[1] for p in parts)), (0.485, 0.485))
    self.assertEqual((max(p[2] for p in parts), max(p[3] for p in parts)), (1, 1))
    # a tile's region is one that both tools take
    region = REGION.search(tiles[0].text)[1]
    self.assertIn(f"Region {region}", views.view("a.png", data, region=region)[0])
    self.assertEqual(shape(views.view_tiles("a.png", data, region=region)[0]), (1, 1))
    cell = views.view_tiles("a.png", data, region="C4", tiles="2x1", offset=1)
    self.assertEqual(len(cell[1]), 2)
    with self.assertRaisesRegex(ValueError, "off the grid"):
      views.view_tiles("a.png", data, region="Z40")

  def test_caption(self):
    text, tiles, _ = views.view_tiles("a.png", picture(4300, 4300))
    self.assertTrue(text.startswith("Items in the overlap bands appear in two tiles"))
    self.assertIn("count by position, not by tile", text.splitlines()[0])
    self.assertEqual(shape(text), (3, 3))
    self.assertIn("Tile r2c1, number 4 of 9: row 2 of 3, column 1 of 3,", tiles[3].text)
    self.assertTrue(tiles[3].text.endswith(
        "Overlaps r2c2 (right), r1c1 (above), r3c1 (below)."), tiles[3].text)
    text, tiles, _ = views.view_tiles("a.png", picture(300, 300))
    self.assertTrue(text.startswith("One tile covers"))
    self.assertNotIn("Overlaps", tiles[0].text)


class Paging(unittest.TestCase):

  def test_all_tiles_in_turn(self):
    data = picture(6800, 4400)
    _, tiles, more = views.view_tiles("/a/s.png", data)
    self.assertEqual(len(tiles), views.MAX_TILES)
    self.assertEqual(more, "[SHORTENED: showed tiles 1-9 of 15. Next part: "
                     'view_tiles(path="/a/s.png", page=1, grid="5x3", offset=10)]')
    _, rest, more = views.view_tiles("/a/s.png", data, tiles="5x3", offset=10)
    self.assertEqual((len(rest), more), (6, "[tiles 10-15 of 15: the last]"))
    self.assertEqual(len(set(boxes(tiles + rest))), 15)
    for offset in (0, 16):
      with self.assertRaisesRegex(ValueError, "numbered 1-15"):
        views.view_tiles("/a/s.png", data, offset=offset)

  def test_the_next_call_keeps_the_region(self):
    _, _, more = views.view_tiles("s.pdf", sheet(48, 36), region="A1:H5")
    self.assertIn('page=1, region="A1:H5", grid="', more)

  def test_bytes(self):
    noise = Image.effect_noise((3000, 3000), 90)
    out = io.BytesIO()
    noise.save(out, "PNG")
    with mock.patch.object(views, "MAX_BYTES", 1_500_000), mock.patch.object(
        views, "TILE_BYTES", 500_000):
      _, tiles, more = views.view_tiles("n.png", out.getvalue(), tiles="3x3")
    self.assertLessEqual(max(len(t.image) for t in tiles), 500_000)
    self.assertLessEqual(sum(len(t.image) for t in tiles), 1_500_000)
    self.assertLess(len(tiles), 9)
    self.assertIn(f"offset={len(tiles) + 1})", more)


class Memory(unittest.TestCase):

  def test_a_pdf_is_never_rendered_whole(self):
    sizes = []
    real = views._rgb  # pylint: disable=protected-access
    with mock.patch.object(views, "_rgb", lambda p: sizes.append(p.size) or real(p)):
      views.view_tiles("a.pdf", sheet(48, 36))
    self.assertEqual(len(sizes), 9)
    self.assertLessEqual(max(map(max, sizes)), views.MAX_EDGE + 2)


class WholePage(unittest.TestCase):

  def test_the_note(self):
    note = "small text may be unreadable at this size"
    for path, data, factor in (("a.png", picture(6800, 4400), "4.5x from 6800 x 4400 px"),
                               ("a.pdf", sheet(34, 22), "4.3x from 192 dpi"),
                               ("a.png", picture(2000, 900), ""),
                               ("a.pdf", sheet(8.5, 11), ""),
                               ("a.pdf", sheet(8.27, 11.69), "")):
      text = views.view(path, data, tiles=True)[0]
      self.assertEqual(note in text, bool(factor), text)
      self.assertIn(factor, text)
      self.assertEqual(f'view_tiles(path="{path}", page=1)' in text, bool(factor))
      self.assertNotIn(note, views.view(path, data, region="A1")[0])
    text = views.view("a.png", picture(6800, 4400))[0]
    self.assertIn(note, text)
    self.assertNotIn("view_tiles", text)  # not offered, so not named

  def test_orientation_tag(self):
    image = Image.new("RGB", (400, 200), "white")
    exif = Image.Exif()
    exif[0x0112] = 6
    out = io.BytesIO()
    image.save(out, "JPEG", exif=exif)
    self.assertIn("200 x 400 px", views.view("a.jpg", out.getvalue())[0])
    self.assertIn("200 x 400 px", views.view_tiles("a.jpg", out.getvalue())[0])


class Routes(unittest.TestCase):

  def setUp(self):
    session = mock.Mock(instruction="x", workdir="/app")
    self.checks = mock.Mock(session=session)
    self.files = {"/app/s.pdf": sheet(34, 22), "/app/n.txt": b"hi"}

    async def fetch(path):
      return (self.files[path], "") if path in self.files else (None, "")

    async def nothing(*_):
      return None

    self.checks.fetch = fetch
    self.reads = sources.Reads(session, self.checks, "/tmp/ple")
    self.reads.save = nothing
    self.routes = views.routes(self.checks, self.reads)
    patch = mock.patch.object(views.installed, "log", nothing)
    patch.start()
    self.addCleanup(patch.stop)

  def call(self, tool="view_tiles", **args):
    """The tool as the model calls it, with the relay answered in place."""
    def relay(route, **fields):
      return json.loads(json.dumps(asyncio.run(self.routes[route](fields))))
    with mock.patch.object(task_mcp, "relay", relay), mock.patch.object(
        task_mcp, "TILES", True):
      return task_mcp.HANDLERS[tool](**args)

  def test_reply_and_coverage(self):
    out = self.call(path="/app/s.pdf")
    kinds = [b["type"] for b in out]
    self.assertEqual(kinds, ["text"] + ["text", "image"] * 9 + ["text"])
    self.assertIn("Next part: view_tiles(", out[-1]["text"])
    for block in out:
      if block["type"] == "image":
        self.assertIsNone(task_mcp.image_problem(
            base64.b64decode(block["data"]), block["mimeType"]))
    seen = lambda: sources.viewed(next(iter(
        self.reads.files["/app/s.pdf"].values()))["boxes"]["1"])
    self.assertTrue(0.4 < seen() < 0.8, seen())
    self.assertEqual(len(self.call(path="/app/s.pdf", grid="5x3", offset=10)), 14)
    self.assertEqual(seen(), 1)

  def test_view_names_the_tool(self):
    self.assertIn("view_tiles(", self.call("view", path="/app/s.pdf")[0]["text"])

  def test_errors(self):
    for args, want in (({"path": ""}, "give the path"), ({"path": "/no"}, "no file"),
                       ({"path": "/app/n.txt"}, "view shows PDF pages"),
                       ({"path": "/app/s.pdf", "page": 3}, "past the end"),
                       ({"path": "/app/s.pdf", "page": "x"}, "page must be a number"),
                       ({"path": "/app/s.pdf", "offset": "x"}, "offset must be a number"),
                       ({"path": "/app/s.pdf", "offset": 99}, "numbered 1-15"),
                       ({"path": "/app/s.pdf", "grid": "big"}, "columns x rows")):
      with self.assertRaisesRegex(ValueError, want):
        self.call(**args)
    self.assertEqual(self.reads.files, {})


class Offered(unittest.TestCase):

  def test_the_bridge(self):
    names = lambda: [t["name"] for t in task_mcp.available_tools()]
    before = names()
    self.assertNotIn("view_tiles", before)
    with mock.patch.object(task_mcp, "TILES", True):
      self.assertEqual(names(), before + ["view_tiles"])

  @unittest.skipIf(engine is None, "serve.py needs its packages")
  def test_serve(self):
    helper, e = engine.SolveTest(), engine
    for env, there in (({"PLE_FLOW": "plain4"}, False),
                       ({"PLE_FLOW": "plain4", "PLE_TILES": "1"}, True),
                       ({"PLE_FLOW": "plain5"}, True),
                       ({"PLE_FLOW": "plain5", "PLE_TILES": "0"}, False)):
      _, calls, _ = helper.solve([([e.init(), e.result("Done.")], 0)] * 4, **env)
      server = json.loads(calls[0].files["mcp.json"])["mcpServers"]["task"]
      self.assertEqual("TASK_TILES" in server["env"], there, env)


if __name__ == "__main__":
  unittest.main()
