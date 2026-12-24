"""Row ranges of large workbooks and structured results of app tools."""

import io
import os
import unittest

import openpyxl

import documents

os.environ.setdefault("TASK_RELAY_URL", "http://127.0.0.1:9")  # never called
try:
  import task_mcp
except ImportError:
  task_mcp = None


class RowRangeTest(unittest.TestCase):

  def sheet(self, rows):
    book = openpyxl.Workbook()
    for i in range(1, 51):
      book.active.append([f"a{i}", i])
    out = io.BytesIO()
    book.save(out)
    return documents._xlsx(out.getvalue(), rows, False).get(1)[1]

  def test_range_keeps_the_real_row_numbers(self):
    text = self.sheet((20, 22))
    self.assertIn("row 20: a20 | 20", text)
    self.assertIn("row 22: a22 | 22", text)
    self.assertNotIn("a19", text)
    self.assertNotIn("a23", text)

  def test_whole_sheet_and_empty_range(self):
    self.assertIn("row 50: a50 | 50", self.sheet(None))
    self.assertIn("no values in these rows", self.sheet((90, 95)))


@unittest.skipIf(task_mcp is None, "task_mcp.py dependencies are not installed")
class StructuredResultTest(unittest.TestCase):

  def call(self, result):
    saved = task_mcp._get_mcp_client
    client = type("C", (), {"call_tool": lambda self, tool, args: result})()
    task_mcp._get_mcp_client = lambda server: client
    try:
      return [b["text"] for b in task_mcp.app_call("s", "t")["content"]]
    finally:
      task_mcp._get_mcp_client = saved

  def test_data_missing_from_the_text_is_added(self):
    out = self.call({"content": [{"type": "text", "text": "2 records"}],
                     "structuredContent": {"rows": [1, 2]}})
    self.assertEqual(out, ["2 records", 'structured result: {"rows": [1, 2]}'])

  def test_repeated_data_is_not_added(self):
    for shown, data in (('{"rows": [1]}', {"rows": [1]}),
                        ("ok", {"result": "ok"}), ("[1]", {"result": [1]})):
      out = self.call({"content": [{"type": "text", "text": shown}],
                       "structuredContent": data})
      self.assertEqual(out, [shown])


if __name__ == "__main__":
  unittest.main()
