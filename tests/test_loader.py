import os
import shutil
import unittest

import polars as pl
import xlsxwriter

from app import loader, pipeline
from app.spec import COLUMNS

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH_ROOT = os.path.join(PROJECT_ROOT, ".tmp", "test_scratch")


def make_scratch(tag):
    """在项目内直接建目录做替身文件（不依赖 TEMP/tempfile，沙箱下 TEMP 不可写）。"""
    os.makedirs(SCRATCH_ROOT, exist_ok=True)
    path = os.path.join(SCRATCH_ROOT, tag)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def data_row(number, time_text, station, tag, **extra):
    values = {name: tag for name in COLUMNS}
    values["本方号码"] = number
    values["开始时间"] = time_text
    values["基站地址"] = station
    values.update(extra)
    return [values[name] for name in COLUMNS]


def write_xlsx(path, sheets):
    workbook = xlsxwriter.Workbook(path)
    try:
        for name, rows in sheets:
            sheet = workbook.add_worksheet(name)
            for r, row in enumerate(rows):
                for c, value in enumerate(row):
                    sheet.write(r, c, value)
    finally:
        workbook.close()


R1 = data_row("n1", "2024-03-01 10:00:00", "A基站", "t1")
R2 = data_row("n2", "2024-03-01 10:01:00", "A基站", "t2")
R3 = data_row("n3", "2024-03-01 11:00:00", "B基站", "t3")
R4 = data_row("n4", "2024/3/1 12:00:00", "B基站", "t4", 通话时长=15)
R5_BAD_TIME = data_row("n5", "不是时间", "C基站", "t5")

HEADER = list(COLUMNS)
BAD_HEADER = ["基站地址", "开始时间"]

GOOD_SHEETS_1 = [
    ("Sheet0", [HEADER, R1, R2, R1]),
    ("Sheet1", [HEADER, R1, R3]),
]
GOOD_SHEETS_2 = [
    ("李鹏飞话单", [HEADER, R3, R4, R5_BAD_TIME]),
    ("坏表头", [BAD_HEADER, ["A基站", "2024-03-01 10:00:00"]]),
]


class LoaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = make_scratch("loader")
        cls.file1 = os.path.join(cls.dir, "一号对象.xlsx")
        cls.file2 = os.path.join(cls.dir, "李鹏飞.xlsx")
        write_xlsx(cls.file1, GOOD_SHEETS_1)
        write_xlsx(cls.file2, GOOD_SHEETS_2)
        open(os.path.join(cls.dir, "~$锁定.xlsx"), "w", encoding="utf-8").close()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_enumerate_sheets(self):
        self.assertEqual(loader.enumerate_sheets(self.file1), ["Sheet0", "Sheet1"])
        self.assertEqual(loader.enumerate_sheets(self.file2), ["李鹏飞话单", "坏表头"])

    def test_read_all_schema(self):
        df = loader.read_all([self.file1])
        self.assertEqual(df.columns, COLUMNS)
        self.assertEqual(len(df.columns), 26)
        for name in COLUMNS:
            self.assertEqual(df.schema[name], pl.Utf8, name)

    def test_dedup_across_files_and_sheets(self):
        df, stats = loader.read_all_with_stats([self.file1, self.file2])
        self.assertEqual(stats.input_rows, 8)
        self.assertEqual(stats.sheets_read, 3)
        self.assertEqual(len(stats.sheets_skipped), 1)
        self.assertIn("坏表头", stats.sheets_skipped[0])
        self.assertEqual(stats.dropped_bad_time, 1)
        self.assertEqual(stats.dedup_rows, 4)
        self.assertEqual(df.height, 4)
        self.assertEqual(sorted(df["本方号码"].to_list()), ["n1", "n2", "n3", "n4"])

    def test_time_normalized(self):
        df = loader.read_all([self.file2, self.file1])
        row = df.filter(pl.col("本方号码") == "n4")
        self.assertEqual(row.height, 1)
        self.assertEqual(row["开始时间"].to_list(), ["2024-03-01 12:00:00"])
        for value in df["开始时间"].to_list():
            self.assertEqual(len(value), 19, value)

    def test_bad_time_dropped_not_fatal(self):
        df, stats = loader.read_all_with_stats([self.file2])
        self.assertEqual(stats.dropped_bad_time, 1)
        self.assertNotIn("n5", df["本方号码"].to_list())
        self.assertEqual(df.height, 2)
        self.assertEqual(stats.dedup_rows, 2)
        self.assertEqual(stats.input_rows, 3)

    def test_progress_callback(self):
        events = []
        loader.read_all([self.file1], progress=lambda stage, done, total: events.append((stage, done, total)))
        self.assertTrue(any(stage == "read" and total == 2 for stage, _done, total in events))
        self.assertTrue(any(stage == "dedup" for stage, _done, _total in events))

    def test_numeric_column_becomes_utf8(self):
        df = loader.read_all([self.file2])
        value = df.filter(pl.col("本方号码") == "n4")["通话时长"].to_list()[0]
        self.assertIsInstance(value, str)

    def test_dedup_after_time_normalization(self):
        path = os.path.join(self.dir, "时间写法不同.xlsx")
        first = data_row("n9", "2026-03-01 10:00:00", "A基站", "t9")
        second = data_row("n9", "2026/03/01 10:00:00", "A基站", "t9")
        write_xlsx(path, [("Sheet0", [list(COLUMNS), first, second])])
        df, stats = loader.read_all_with_stats([path])
        self.assertEqual(stats.input_rows, 2)
        self.assertEqual(stats.dropped_bad_time, 0)
        self.assertEqual(stats.dedup_rows, 1)
        self.assertEqual(df.height, 1)
        self.assertEqual(df["开始时间"].to_list(), ["2026-03-01 10:00:00"])

    def test_empty_input_list(self):
        df, stats = loader.read_all_with_stats([])
        self.assertEqual(df.height, 0)
        self.assertEqual(df.columns, COLUMNS)
        self.assertEqual(stats.input_rows, 0)


class CollectInputsTest(unittest.TestCase):
    def test_collects_dir_recursively_and_skips_lock(self):
        base = make_scratch("collect")
        try:
            sub = os.path.join(base, "子目录")
            os.makedirs(sub, exist_ok=True)
            for name in ("a.xlsx", "~$a.xlsx", "note.txt"):
                open(os.path.join(base, name), "w", encoding="utf-8").close()
            open(os.path.join(sub, "b.XLSX"), "w", encoding="utf-8").close()
            files = pipeline.collect_inputs([base])
            names = sorted(os.path.basename(item).lower() for item in files)
            self.assertEqual(names, ["a.xlsx", "b.xlsx"])
        finally:
            shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
