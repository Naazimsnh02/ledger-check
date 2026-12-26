# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Shows the agent a PDF page or an image, whole or zoomed in (issue 4).

The agent's `view` tool (task-tools.ts) posts to the relay route `tools/view`.
The harness copies the file out of the task's container (`gate.Gate.fetch`),
renders the page with pypdfium2 or opens the image with Pillow, and returns a
picture at most `MAX_EDGE` pixels a side. Without a region it shows the whole
page with a grid whose labels sit in a margin outside the page: columns A, B,
C... and rows 1, 2, 3.... With a region, such as the cell "C4", the block
"C4:E5", a box of fractions "0.6,0.7,1,1" or "bottom-right", it renders only
that part at a higher resolution, so small text such as a dimension on a
drawing can be read. Nothing is written in the task's container.

`view_tiles` (relay route `tools/view_tiles`) shows a page, or a region of it, as
overlapping close-ups at about its native resolution, `MAX_TILES` a call.
Each is rendered or cropped on its own, never cut from a whole page at full zoom.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import io
import math
import posixpath
import re
import threading
from typing import Any

import documents
import gate
import installed
import taskbridge

try:
  from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps  # pylint: disable=g-import-not-at-top
except ImportError:  # the tests of other parts may run without it
  Image = ImageChops = ImageDraw = ImageFont = ImageOps = None
try:
  import pypdfium2  # pylint: disable=g-import-not-at-top
except ImportError:
  pypdfium2 = None

# The longest side of a picture: what Claude takes without shrinking it, and a
# few tiles for Gemini.
MAX_EDGE = 1568
# The grid on a whole page: this many columns, and rows to make square-ish cells.
COLUMNS = 8
MIN_ROWS, MAX_ROWS = 2, 16
MARGIN = 26  # pixels around the page, for the grid's labels
# Context kept around a zoomed region, as a share of the page on each side.
PAD = 0.015
# The most a PDF is zoomed (pixels per point: 12 is 864 dpi), and an image.
MAX_SCALE = 12.0
MAX_UPSCALE = 3.0
# A picture is sent as PNG, or as JPEG when the PNG would be larger than this.
MAX_BYTES = 3_500_000
# Close-up tiles: the most in one reply and in a grid's row or column, the share
# of a tile that its neighbour repeats, and how far a tile may be scaled down
# before the grid gets another row or column.
MAX_TILES = 9
MAX_GRID = 26
OVERLAP = 0.12
TILE_SQUEEZE = 1.1
# All tiles of a reply together keep to MAX_BYTES, so one takes a third at most.
TILE_BYTES = MAX_BYTES // 3
# What counts as a PDF page's native resolution: this for drawn content, and that
# of the scan, up to a limit, for a page made of pictures alone.
PDF_DPI = 192
MAX_SCAN_DPI = 300
# A whole page scaled down by more than this says so.
SMALL_TEXT = 1.5
IMAGES = frozenset(".png .jpg .jpeg .gif .webp .bmp .tif .tiff".split())
NAMED = {
    "top-left": (0.0, 0.0, 0.5, 0.5),
    "top-right": (0.5, 0.0, 1.0, 0.5),
    "bottom-left": (0.0, 0.5, 0.5, 1.0),
    "bottom-right": (0.5, 0.5, 1.0, 1.0),
    "top": (0.0, 0.0, 1.0, 0.5),
    "bottom": (0.0, 0.5, 1.0, 1.0),
    "left": (0.0, 0.0, 0.5, 1.0),
    "right": (0.5, 0.0, 1.0, 1.0),
    "center": (0.25, 0.25, 0.75, 0.75),
    "centre": (0.25, 0.25, 0.75, 0.75),
}
REGIONS = (
    'a cell "C4", a block "C4:E5", a box of fractions from the top-left'
    ' "0.6,0.7,1,1", or top-left, top-right, bottom-left, bottom-right, center'
)
if Image is not None:
  Image.MAX_IMAGE_PIXELS = 300_000_000  # big scans, but not a memory bomb

Box = tuple[float, float, float, float]  # x0, y0, x1, y1 as page fractions


def grid(width: float, height: float) -> tuple[int, int]:
  """The grid for a page of this shape: `COLUMNS` columns, and rows."""
  rows = round(COLUMNS * height / width) if width > 0 else COLUMNS
  return COLUMNS, min(max(rows, MIN_ROWS), MAX_ROWS)


def parse_region(text: str | None, columns: int, rows: int) -> Box | None:
  """Reads a region: a cell, a block, a box of fractions or a named part.

  Args:
    text: What the agent asked for, or None for the whole page.
    columns: The grid's columns.
    rows: The grid's rows.

  Returns:
    The region as fractions of the page, or None for the whole page.

  Raises:
    ValueError: If the region is not understood or lies off the grid.
  """
  key = re.sub(r"[\s_]+", "-", (text or "").strip().lower())
  if key in ("", "all", "whole", "page", "full", "whole-page"):
    return None
  if key in NAMED:
    return NAMED[key]
  cells = re.fullmatch(r"([a-z])(\d+)(?:[-:]+([a-z])(\d+))?", key)
  if cells:
    c0, r0 = ord(cells[1]) - 97, int(cells[2]) - 1
    c1 = ord(cells[3]) - 97 if cells[3] else c0
    r1 = int(cells[4]) - 1 if cells[4] else r0
    c0, c1 = sorted((c0, c1))
    r0, r1 = sorted((r0, r1))
    if c1 >= columns or r1 >= rows or r0 < 0:
      raise ValueError(
          f'region "{text}" is off the grid, which has columns'
          f" A-{chr(64 + columns)} and rows 1-{rows}"
      )
    return (c0 / columns, r0 / rows, (c1 + 1) / columns, (r1 + 1) / rows)
  bits = [b for b in re.split(r"[,;\s]+", (text or "").strip()) if b]
  try:
    numbers = [float(b.rstrip("%")) for b in bits]
  except ValueError:
    numbers = []
  if len(numbers) == 4:
    if max(numbers) > 1:  # percentages
      numbers = [n / 100 for n in numbers]
    x0, y0, x1, y1 = numbers
    if 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1:
      return (x0, y0, x1, y1)
    raise ValueError(
        f'region "{text}" must be x0,y0,x1,y1 with 0 <= x0 < x1 <= 1 and'
        " 0 <= y0 < y1 <= 1, from the top-left"
    )
  raise ValueError(f'region "{text}" is not understood: give {REGIONS}')


def _padded(box: Box) -> Box:
  """`box` with `PAD` of context on each side, within the page."""
  x0, y0, x1, y1 = box
  return (max(0.0, x0 - PAD), max(0.0, y0 - PAD), min(1.0, x1 + PAD),
          min(1.0, y1 + PAD))


def _font(size: int):
  try:
    return ImageFont.load_default(size=size)
  except (TypeError, OSError):  # an old Pillow, or no FreeType
    return ImageFont.load_default()


def with_grid(picture, columns: int, rows: int):
  """`picture` in a white margin holding the grid's labels, with its lines."""
  width, height = picture.size
  canvas = Image.new("RGB", (width + 2 * MARGIN, height + 2 * MARGIN), "white")
  canvas.paste(picture, (MARGIN, MARGIN))
  layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
  draw = ImageDraw.Draw(layer)
  line, ink = (220, 30, 30, 110), (200, 20, 20, 255)
  for c in range(1, columns):
    x = MARGIN + round(c * width / columns)
    draw.line([(x, MARGIN), (x, MARGIN + height)], fill=line, width=1)
  for r in range(1, rows):
    y = MARGIN + round(r * height / rows)
    draw.line([(MARGIN, y), (MARGIN + width, y)], fill=line, width=1)
  draw.rectangle(
      [MARGIN - 1, MARGIN - 1, MARGIN + width, MARGIN + height], outline=line
  )
  font = _font(16)

  def label(x: float, y: float, text: str) -> None:  # centred on (x, y)
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    draw.text(
        (x - (right - left) / 2 - left, y - (bottom - top) / 2 - top),
        text,
        fill=ink,
        font=font,
    )

  for c in range(columns):
    x = MARGIN + (c + 0.5) * width / columns
    for y in (MARGIN / 2, MARGIN + height + MARGIN / 2):
      label(x, y, chr(65 + c))
  for r in range(rows):
    y = MARGIN + (r + 0.5) * height / rows
    for x in (MARGIN / 2, MARGIN + width + MARGIN / 2):
      label(x, y, str(r + 1))
  return Image.alpha_composite(canvas.convert("RGBA"), layer).convert("RGB")


def _rgb(picture):
  """`picture` as RGB, transparent parts on white."""
  if picture.mode in ("RGBA", "LA") or "transparency" in picture.info:
    picture = picture.convert("RGBA")
    back = Image.new("RGB", picture.size, "white")
    back.paste(picture, mask=picture.getchannel("A"))
    return back
  return picture.convert("RGB")


def encode(picture, most: int = MAX_BYTES) -> tuple[bytes, str]:
  """PNG bytes, or JPEG when the PNG is over `most` bytes, and the MIME type."""
  while True:
    out = io.BytesIO()
    picture.save(out, "PNG")
    if out.tell() <= most:
      return out.getvalue(), "image/png"
    for quality in (88, 75):
      out = io.BytesIO()
      picture.save(out, "JPEG", quality=quality)
      if out.tell() <= most:
        return out.getvalue(), "image/jpeg"
    picture = picture.resize(
        (max(1, picture.width * 3 // 4), max(1, picture.height * 3 // 4)),
        Image.LANCZOS,
    )


def _where(box: Box) -> str:
  x0, y0, x1, y1 = box
  return f"x {x0:.0%}-{x1:.0%}, y {y0:.0%}-{y1:.0%} of the page"


def _grid_note(columns: int, rows: int) -> str:
  return (
      f"The whole page, with the harness's grid: columns A-{chr(64 + columns)},"
      f" rows 1-{rows}, labelled in red in the margin (not part of the file)."
      f" To zoom in, call view again with region: {REGIONS}."
  )


def _scaled_note(factor: float, native: str, closer: str) -> str:
  """The sentence for a whole page shown much smaller than it is, or nothing."""
  if factor <= SMALL_TEXT:
    return ""
  return (f" It is scaled down about {factor:.1f}x from {native}, so small text may be"
          f" unreadable at this size; {closer}.")


def _pdf_dpi(pg) -> float:
  """A PDF page's native resolution (see `PDF_DPI`)."""
  try:
    pixels = area = 0.0
    for item in pg.get_objects(max_depth=1):
      if item.type != pypdfium2.raw.FPDF_PAGEOBJ_IMAGE:
        return PDF_DPI
      wide, high = item.get_px_size()
      left, bottom, right, top = item.get_bounds()
      pixels += wide * high
      area += (right - left) * (top - bottom)
    width, height = pg.get_size()
    if pixels > 0 and area >= width * height / 2:
      return min(MAX_SCAN_DPI, 72 * math.sqrt(pixels / area))
  except Exception:  # pylint: disable=broad-exception-caught
    pass  # an odd object: the page is still shown
  return PDF_DPI


def _open_pdf(data: bytes, page: int) -> tuple[Any, Any, str]:
  """The PDF, its page `page` and the line that names it; the caller closes both."""
  if pypdfium2 is None:
    raise documents.Unreadable("the harness has no PDF renderer (pypdfium2)")
  try:
    pdf = pypdfium2.PdfDocument(data)
  except Exception as exc:  # pylint: disable=broad-exception-caught
    raise documents.Unreadable(
        f"it does not open as a PDF ({str(exc)[:200]})"
    ) from None
  try:
    count = len(pdf)
    if not 1 <= page <= count:
      raise ValueError(
          f"page {page} is past the end: it has {count}"
          f" page{'s' if count != 1 else ''}"
      )
    pg = pdf[page - 1]
    width, height = pg.get_size()
    return pdf, pg, f"page {page} of {count}, {width / 72:.1f} x {height / 72:.1f} in."
  except BaseException:
    pdf.close()
    raise


def _pdf_part(pg, box: Box) -> tuple[Any, float]:
  """Renders `box` of a PDF page alone, and the scale it took."""
  width, height = pg.get_size()
  x0, y0, x1, y1 = box
  scale = min(MAX_SCALE, MAX_EDGE / max((x1 - x0) * width, (y1 - y0) * height))
  crop = (x0 * width, (1 - y1) * height, (1 - x1) * width, y0 * height)
  return _rgb(pg.render(scale=scale, crop=crop).to_pil()), scale


def _pdf(data: bytes, page: int, region: str | None, closer: str) -> tuple[Any, str]:
  """Renders a PDF page, whole with the grid or one region of it."""
  pdf, pg, head = _open_pdf(data, page)
  try:
    try:
      width, height = pg.get_size()
      columns, rows = grid(width, height)
      box = parse_region(region, columns, rows)
      if box is None:
        scale = (MAX_EDGE - 2 * MARGIN) / max(width, height)
        picture = with_grid(_rgb(pg.render(scale=scale).to_pil()), columns, rows)
        dpi = _pdf_dpi(pg)
        note = _scaled_note(dpi / (scale * 72), f"{dpi:.0f} dpi", closer)
        return picture, f"{head} {_grid_note(columns, rows)}{note}"
      x0, y0, x1, y1 = _padded(box)
      picture, scale = _pdf_part(pg, (x0, y0, x1, y1))
      most = " (the most the harness zooms)" if scale >= MAX_SCALE else ""
      return picture, (
          f"{head} Region {region.strip()} ({_where((x0, y0, x1, y1))}) at"
          f" {scale * 72:.0f} dpi{most}."
      )
    finally:
      pg.close()
  finally:
    pdf.close()


def _open_image(data: bytes, frame: int) -> tuple[Any, str]:
  """Opens an image, upright and in its own colour mode, and the line that names it."""
  if Image is None:
    raise documents.Unreadable("the harness has no image reader (Pillow)")
  try:
    picture = Image.open(io.BytesIO(data))
    frames = getattr(picture, "n_frames", 1)
    if not 1 <= frame <= frames:
      raise ValueError(
          f"frame {frame} is past the end: it has {frames}"
          f" frame{'s' if frames != 1 else ''}"
      )
    picture.seek(frame - 1)
    picture.load()
    if picture.getexif().get(0x0112, 1) != 1:  # turned by its orientation tag
      picture = ImageOps.exif_transpose(picture)
  except ValueError:
    raise
  except Exception as exc:  # pylint: disable=broad-exception-caught
    raise documents.Unreadable(
        f"it does not open as an image ({type(exc).__name__}: {exc})"[:300]
    ) from None
  width, height = picture.size
  return picture, f"{width} x {height} px" + (
      f", frame {frame} of {frames}" if frames > 1 else ""
  ) + "."


def _image(data: bytes, frame: int, region: str | None, closer: str) -> tuple[Any, str]:
  """Opens an image, whole with the grid or one region of it, zoomed."""
  picture, head = _open_image(data, frame)
  picture = _rgb(picture)
  width, height = picture.size
  columns, rows = grid(width, height)
  box = parse_region(region, columns, rows)
  if box is None:
    fit = min(1.0, (MAX_EDGE - 2 * MARGIN) / max(width, height))
    if fit < 1:
      picture = picture.resize(
          (max(1, round(width * fit)), max(1, round(height * fit))),
          Image.LANCZOS,
      )
    note = _scaled_note(1 / fit, f"{width} x {height} px", closer)
    return with_grid(picture, columns, rows), f"{head} {_grid_note(columns, rows)}{note}"
  x0, y0, x1, y1 = _padded(box)
  left, top = round(x0 * width), round(y0 * height)
  right = max(left + 1, round(x1 * width))
  bottom = max(top + 1, round(y1 * height))
  part = picture.crop((left, top, right, bottom))
  factor = min(MAX_UPSCALE, MAX_EDGE / max(part.width, part.height))
  if abs(factor - 1) > 0.01:
    part = part.resize(
        (max(1, round(part.width * factor)), max(1, round(part.height * factor))),
        Image.LANCZOS,
    )
  return part, (
      f"{head} Region {region.strip()} ({_where((x0, y0, x1, y1))}),"
      f" {right - left} x {bottom - top} px shown at {factor:.1f}x."
  )


def _is_pdf(path: str, data: bytes) -> bool:
  """Whether the file is a PDF rather than an image; raises if it is neither."""
  if not data:
    raise documents.Unreadable("the file is empty")
  ext = posixpath.splitext(path.lower())[1]
  if ext == ".pdf" or data[:5] == b"%PDF-":
    return True
  if ext in IMAGES or ext == "":
    return False
  raise documents.Unreadable(
      "view shows PDF pages and images (PNG, JPEG, GIF, WebP, BMP, TIFF);"
      " read_document reads the text of other documents"
  )


def view(
    path: str, data: bytes, page: int = 1, region: str | None = None,
    tiles: bool = False,
) -> tuple[str, bytes, str]:
  """Renders a PDF page or an image for the agent.

  Args:
    path: The file's path, as the agent gave it.
    data: The file's bytes.
    page: The PDF page, or the image's frame, from 1.
    region: The part to zoom into (see `parse_region`), or None for all.
    tiles: Whether the agent has `view_tiles`, for the note on a scaled-down page.

  Returns:
    A line about what is shown, the picture's bytes and its MIME type.

  Raises:
    documents.Unreadable: If the file is not a PDF or an image it can open.
    ValueError: If the page or the region is not understood.
  """
  closer = "zoom in with region for close-ups"
  if tiles:
    closer = ("close-up tiles are available with "
              + taskbridge.next_call("view_tiles", path=path, page=page))
  if _is_pdf(path, data):
    with documents.PDFIUM:
      picture, text = _pdf(data, page, region, closer)
  else:
    picture, text = _image(data, page, region, closer)
  image, mime = encode(picture)
  return f"{path}: {text}", image, mime


def _lean(picture):
  """An RGB picture in grey when it holds no colour: the same pixels, fewer bytes."""
  red, green, blue = picture.split()
  if (ImageChops.difference(red, green).getbbox()
      or ImageChops.difference(green, blue).getbbox()):
    return picture
  return green


def _split(length: float) -> int:
  """How many overlapping tiles keep `length` native pixels about that size."""
  most = MAX_EDGE * TILE_SQUEEZE
  if length <= most:
    return 1
  return min(MAX_GRID, 1 + math.ceil((length / most - 1) / (1 - OVERLAP) - 1e-9))


def parse_tiles(text: str | None) -> tuple[int, int] | None:
  """Reads a tile grid such as "3x2" (columns x rows), or None to choose one."""
  if not (text or "").strip():
    return None
  match = re.fullmatch(r"\s*(\d{1,4})\s*[xX\u00d7,]\s*(\d{1,4})\s*", text)
  if match and all(1 <= int(n) <= MAX_GRID for n in match.groups()):
    return int(match[1]), int(match[2])
  raise ValueError(
      f'grid "{text}" is not understood: give columns x rows, such as "3x2", each'
      f" from 1 to {MAX_GRID}"
  )


def spread(start: float, end: float, count: int) -> list[tuple[float, float]]:
  """`count` equal spans from `start` to `end`, each repeating `OVERLAP` of the last."""
  size = (end - start) / (1 + (count - 1) * (1 - OVERLAP))
  step = size * (1 - OVERLAP)
  spans = [(start + i * step, start + i * step + size) for i in range(count)]
  spans[-1] = (spans[-1][0], end)
  return spans


@dataclasses.dataclass(frozen=True)
class Tile:
  """One close-up: its caption, picture and MIME type, and the line for `Reads.view`."""

  text: str
  image: bytes
  mime: str
  noted: str


_ONE_IMAGE = threading.Lock()  # tiles hold one decoded image in memory at a time


def _tiles(
    path: str, head: str, width: float, height: float, cut: Any, page: int,
    region: str | None, asked: tuple[int, int] | None, offset: int
) -> tuple[str, list[Tile], str]:
  """The tiles from number `offset` on, as many as one reply holds.

  Args:
    path: The file's path, as the agent gave it.
    head: The line that names the page.
    width: The page's native width in pixels.
    height: The page's native height in pixels.
    cut: Gives a box's picture and the words for its size.
    page: The page or frame, for the next call.
    region: The part to show, as the agent gave it.
    asked: The grid the agent asked for, as columns and rows.
    offset: The first tile to show, from 1.
  """
  box = parse_region(region, *grid(width, height))
  x0, y0, x1, y1 = _padded(box) if box else (0.0, 0.0, 1.0, 1.0)
  columns, rows = asked or (
      _split((x1 - x0) * width), _split((y1 - y0) * height))
  total = columns * rows
  if not 1 <= offset <= total:
    raise ValueError(
        f"offset {offset} is outside the tiles, which are numbered 1-{total}")
  across, down = spread(x0, x1, columns), spread(y0, y1, rows)
  shown: list[Tile] = []
  used = 0
  for n in range(offset, min(total, offset + MAX_TILES - 1) + 1):
    r, c = divmod(n - 1, columns)
    part = (across[c][0], down[r][0], across[c][1], down[r][1])
    picture, size = cut(part)
    image, mime = encode(_lean(picture), TILE_BYTES)
    if shown and used + len(image) > MAX_BYTES:
      break
    used += len(image)
    beside = [f"r{r + 1 + dr}c{c + 1 + dc} ({side})" for side, dr, dc in (
        ("left", 0, -1), ("right", 0, 1), ("above", -1, 0), ("below", 1, 0))
              if 0 <= r + dr < rows and 0 <= c + dc < columns]
    bounds = ",".join(f"{v:.4f}".rstrip("0").rstrip(".") for v in part)
    caption = (
        f'Tile r{r + 1}c{c + 1}, number {n} of {total}: row {r + 1} of {rows}, column'
        f' {c + 1} of {columns}, region "{bounds}" ({_where(part)}), {size}.'
        + (f" Overlaps {', '.join(beside)}." if beside else ""))
    shown.append(Tile(caption, image, mime, f"{path}: {head} {caption}"))
  guide = (
      "Items in the overlap bands appear in two tiles (up to four at a corner), so count"
      " by position, not by tile." if total > 1 else
      "One tile covers all of it at this size, so nothing appears twice.")
  what = f"Region {region.strip()}" if box else "The whole page"
  text = (
      f"{guide}\n{path}: {head} {what} in {total} close-up tile{'s' if total > 1 else ''},"
      f" {columns} column{'s' if columns > 1 else ''} x {rows} row{'s' if rows > 1 else ''},"
      " numbered along each row from the top-left. A tile's region can be given to view or"
      " view_tiles to look closer.")
  end = offset + len(shown) - 1
  if end == total:
    more = f"[tiles {offset}-{total} of {total}: the last]" if offset > 1 else ""
  else:
    call = {"path": path, "page": page, **({"region": region} if box else {}),
            "grid": f"{columns}x{rows}", "offset": end + 1}
    more = taskbridge.shortened(
        f"tiles {offset}-{end} of {total}", taskbridge.next_call("view_tiles", **call)
    ).strip()
  return text, shown, more


def view_tiles(
    path: str, data: bytes, page: int = 1, region: str | None = None,
    tiles: str | None = None, offset: int = 1,
) -> tuple[str, list[Tile], str]:
  """Shows a PDF page or an image as overlapping close-ups.

  Args:
    path: The file's path, as the agent gave it.
    data: The file's bytes.
    page: The PDF page, or the image's frame, from 1.
    region: The part to show (see `parse_region`), or None for all.
    tiles: Columns x rows, such as "3x2"; None chooses them so that a tile keeps
      about the page's native resolution.
    offset: The first tile to show, from 1 and along each row.

  Returns:
    The lines about them all, the tiles, and the line with the next call, if any.

  Raises:
    documents.Unreadable: If the file is not a PDF or an image it can open.
    ValueError: If an argument is not understood.
  """
  asked = parse_tiles(tiles)
  if _is_pdf(path, data):
    with documents.PDFIUM:
      pdf, pg, head = _open_pdf(data, page)
      try:
        dots = _pdf_dpi(pg) / 72
        width, height = pg.get_size()

        def render(part: Box) -> tuple[Any, str]:
          picture, scale = _pdf_part(pg, part)
          return picture, f"at {scale * 72:.0f} dpi"

        return _tiles(path, head, width * dots, height * dots, render, page, region,
                      asked, offset)
      finally:
        pg.close()
        pdf.close()
  with _ONE_IMAGE:
    whole, head = _open_image(data, page)
    width, height = whole.size

    def crop(part: Box) -> tuple[Any, str]:
      left, top = int(part[0] * width), int(part[1] * height)
      right = min(width, max(left + 1, math.ceil(part[2] * width)))
      bottom = min(height, max(top + 1, math.ceil(part[3] * height)))
      picture = _rgb(whole.crop((left, top, right, bottom)))
      wide, high = picture.size
      factor = min(MAX_UPSCALE, MAX_EDGE / max(wide, high))
      if factor < 1 or factor >= 1.5:  # nearly native size: left as it is
        picture = picture.resize(
            (max(1, round(wide * factor)), max(1, round(high * factor))), Image.LANCZOS)
      else:
        factor = 1.0
      return picture, f"{wide} x {high} px shown at {factor:.2f}x"

    return _tiles(path, head, width, height, crop, page, region, asked, offset)


def routes(checks: gate.Gate, reads: Any = None) -> dict[str, Any]:
  """The relay routes of the `view` and `view_tiles` tools, for `gate.GateRelay`.

  `reads` (sources.Reads, the plain3 flow) notes what was shown.
  """

  async def ask(tool: str, fields: dict[str, Any], render: Any) -> Any:
    """`render(path, data, page, region)` on the file asked for, or the error's reply."""
    path = str(fields.get("path") or "").strip()
    region = fields.get("region")
    region = str(region) if region not in (None, "") else None
    try:
      page = int(fields.get("page") or 1)
    except (TypeError, ValueError):
      return {"ok": False, "error": f"page must be a number, not {fields.get('page')!r}"}
    if not path:
      return {"ok": False, "error": "give the path of the PDF or image to view"}
    try:
      data, reason = await checks.fetch(path)
      if data is None:
        if reason.startswith(gate.TOO_LARGE):
          reason = "it is too large for the harness to copy"
        raise documents.Unreadable(reason or "there is no file there")
      result = await asyncio.to_thread(render, path, data, page, region)
    except (documents.Unreadable, ValueError) as exc:
      await installed.log(checks.session, f"{tool} {path}: failed: {exc}"[:500])
      return {"ok": False, "error": f"{path}: {exc}"}
    except Exception as exc:  # pylint: disable=broad-exception-caught
      await installed.log(
          checks.session, f"{tool} {path}: failed: {type(exc).__name__}: {exc}"[:500]
      )
      return {
          "ok": False,
          "error": f"{path} could not be shown ({type(exc).__name__}: {exc})"[:500],
      }
    size = (f"{len(result[1])} tiles, {sum(len(t.image) for t in result[1]):,} bytes"
            if tool == "view_tiles" else f"{len(result[1]):,} bytes {result[2]}")
    await installed.log(
        checks.session,
        f"{tool} {path}: page {page}, region {region or 'all'}, {size}"[:500],
    )
    if reads is not None:
      for line in ([t.noted for t in result[1]] if tool == "view_tiles" else [result[0]]):
        reads.view(path, line)
      await reads.save()
    return result

  async def show(fields: dict[str, Any]) -> dict[str, Any]:
    result = await ask("view", fields, lambda *a: view(*a, tiles=bool(fields.get("tiles"))))
    if isinstance(result, dict):
      return result
    text, image, mime = result
    return {
        "ok": True,
        "text": text,
        "image_b64": base64.b64encode(image).decode(),
        "mime": mime,
    }

  async def show_tiles(fields: dict[str, Any]) -> dict[str, Any]:
    offset = fields.get("offset")
    try:
      offset = 1 if offset in (None, "") else int(offset)
    except (TypeError, ValueError):
      return {"ok": False, "error": f"offset must be a number, not {offset!r}"}
    tiles = str(fields.get("grid") or "") or None
    result = await ask("view_tiles", fields, lambda *a: view_tiles(*a, tiles, offset))
    if isinstance(result, dict):
      return result
    text, shown, more = result
    return {
        "ok": True,
        "text": text,
        "tiles": [{"text": t.text, "image_b64": base64.b64encode(t.image).decode(),
                   "mime": t.mime} for t in shown],
        "more": more,
    }

  return {"tools/view": show, "tools/view_tiles": show_tiles}
