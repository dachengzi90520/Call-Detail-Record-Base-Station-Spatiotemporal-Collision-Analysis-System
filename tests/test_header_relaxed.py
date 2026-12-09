"""V2.0.1 放宽表头校验的回归用例：必需列齐全就读取，可选列缺失按空值补齐。"""
import os
import shutil
import unittest

import polars as pl
import xlsxwriter

from app import loader, pipeline
from app.spec import COLUMNS, REQUIRED_COLUMNS

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH_ROOT = os.path.join(PROJECT_ROOT, ".tmp", "test_scratch")

OPTIONAL_DROPPED = ["IMSI", "IMEI", "LAC", "CI"]
NARROW_COLUMNS = [name for name in COLUMNS if name not in OPTIONAL_DROPPED]


def make_scratch(tag):
    """在项目内建目录做替身文件（不依赖 TEMP，沙箱下 TEMP 不可写）。"""
    os.makedirs(SCRATCH_ROOT, exist_ok=True)
    path = os.path.join(SCRATCH_ROOT, tag)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def row(columns, number, time_text, station, tag):
    values = {name: tag for name in columns}
    values["本方号码"] = number
    values["开始时间"] = time_text
    values["基站地址"] = station
    return [values[name] for name in columns]


def write_xlsx(path, sheets):
    workbook = xlsxwriter.Workbook(path)
    try:
        for name, rows in sheets:
            sheet = workbook.add_worksheet(name)
            for r, values in enumerate(rows):
                for c, value in enumerate(values):
                    sheet.write(r, c, value)
    finally:
        workbook.close()


class RelaxedHeaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = make_scratch("relaxed_header")
        # 22 列表头（少 IMSI/IMEI/LAC/CI），两个 sheet，其中一行重复。
        cls.narrow = os.path.join(cls.dir, "卜祥银15264725666.xlsx")
        write_xlsx(cls.narrow, [
            ("Sheet1", [NARROW_COLUMNS,
                        row(NARROW_COLUMNS, "n1", "2024-03-01 10:00:00", "A基站", "t1"),
                        row(NARROW_COLUMNS, "n2", "2024-03-01 10:01:00", "A基站", "t2")]),
            ("Sheet2", [NARROW_COLUMNS,
                        row(NARROW_COLUMNS, "n1", "2024-03-01 10:00:00", "A基站", "t1"),
                        row(NARROW_COLUMNS, "n3", "2024-03-01 11:00:00", "B基站", "t3")]),
        ])
        # 三个 sheet，各缺一个必需列。
        cls.missing_required = os.path.join(cls.dir, "缺必需列.xlsx")
        no_time = [name for name in COLUMNS if name != "开始时间"]
        no_number = [name for name in COLUMNS if name != "本方号码"]
        no_station = [name for name in COLUMNS if name != "基站地址"]
        write_xlsx(cls.missing_required, [
            ("缺开始时间", [no_time, ["n9", "A基站"]]),
            ("缺本方号码", [no_number, ["2024-03-01 10:00:00", "A基站"]]),
            ("缺基站地址", [no_station, ["n9", "2024-03-01 10:00:00"]]),
        ])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_narrow_header_is_read(self):
        df, stats = loader.read_all_with_stats([self.narrow])
        self.assertEqual(stats.sheets_read, 2)
        self.assertEqual(stats.sheets_skipped, [])
        self.assertEqual(stats.input_rows, 4)
        self.assertGreater(stats.input_rows, 0)

    def test_narrow_header_dedup_keeps_26_columns(self):
        df, stats = loader.read_all_with_stats([self.narrow])
        self.assertEqual(df.columns, COLUMNS)
        self.assertEqual(len(df.columns), 26)
        self.assertEqual(stats.dedup_rows, 3)
        self.assertEqual(df.height, 3)
        for name in COLUMNS:
            self.assertEqual(df.schema[name], pl.Utf8, name)
        for name in OPTIONAL_DROPPED:
            self.assertEqual(df[name].to_list(), [None, None, None], name)
        self.assertEqual(sorted(df["本方号码"].to_list()), ["n1", "n2", "n3"])

    def test_optional_missing_aggregated_per_file(self):
        _df, stats = loader.read_all_with_stats([self.narrow])
        self.assertEqual(list(stats.optional_missing), ["卜祥银15264725666.xlsx"])
        self.assertEqual(stats.optional_missing["卜祥银15264725666.xlsx"], OPTIONAL_DROPPED)
        # 同一文件的 2 个 sheet 只报一次。
        self.assertEqual(len(stats.warnings), 1)
        warning = stats.warnings[0]
        self.assertIn("卜祥银15264725666.xlsx", warning)
        self.assertIn("IMSI,IMEI,LAC,CI", warning)
        self.assertIn("不影响分析", warning)

    def test_missing_required_column_skips_sheet(self):
        df, stats = loader.read_all_with_stats([self.missing_required])
        self.assertEqual(stats.sheets_read, 0)
        self.assertEqual(stats.input_rows, 0)
        self.assertEqual(df.height, 0)
        self.assertEqual(len(stats.sheets_skipped), 3)
        joined = "\n".join(stats.sheets_skipped)
        self.assertIn("缺开始时间", joined)
        self.assertIn("缺本方号码", joined)
        self.assertIn("缺基站地址", joined)
        self.assertIn("开始时间", stats.sheets_skipped[0])
        self.assertIn("本方号码", stats.sheets_skipped[1])
        self.assertIn("基站地址", stats.sheets_skipped[2])
        self.assertTrue(all("必需列" in item for item in stats.sheets_skipped))

    def test_required_columns_tuple(self):
        self.assertEqual(tuple(REQUIRED_COLUMNS), ("开始时间", "本方号码", "基站地址"))

    def test_run_job_raises_when_no_sheet_read(self):
        req = pipeline.JobRequest(paths=[self.missing_required], window_minutes=5,
                                  min_numbers=2, out_path=os.path.join(self.dir, "out.xlsx"))
        with self.assertRaises(OSError) as ctx:
            pipeline.run_job(req)
        message = str(ctx.exception)
        self.assertIn("没有任何 sheet 被读取", message)
        self.assertIn("表头缺少必需列", message)
        self.assertIn("缺开始时间", message)


if __name__ == "__main__":
    unittest.main()
