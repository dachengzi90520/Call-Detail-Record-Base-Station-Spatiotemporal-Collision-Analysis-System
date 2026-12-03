import os
import tempfile
import unittest

import polars as pl

from app import engine, exporter
from app.spec import COLLISION_COLUMN, COLUMNS, MERGE_COLUMN, normalize_station, parse_time

RESULT_COLUMNS = ["基站地址", COLLISION_COLUMN(5), "开始时间", "本方号码", MERGE_COLUMN]


def make_df(rows):
    data = {name: [] for name in COLUMNS}
    for row in rows:
        for name in COLUMNS:
            data[name].append(row.get(name, ""))
    return pl.DataFrame({name: pl.Series(name, values, dtype=pl.Utf8) for name, values in data.items()})


def rec(station, time_text, number):
    return {"基站地址": station, "开始时间": time_text, "本方号码": number}


def rows_of(df):
    return [tuple(row) for row in df.iter_rows()]


class SpecTest(unittest.TestCase):
    def test_normalize_station_collapses_space_and_width(self):
        self.assertEqual(normalize_station("  济宁　市　"), "济宁 市")
        self.assertEqual(normalize_station("济宁   市区\t基站"), "济宁 市区 基站")
        self.assertEqual(normalize_station("ＡＢＣ基站"), "ABC基站")
        self.assertEqual(normalize_station(None), "")
        self.assertEqual(normalize_station("   "), "")

    def test_parse_time(self):
        self.assertEqual(parse_time("2024-03-01 08:30:00").strftime("%Y-%m-%d %H:%M:%S"), "2024-03-01 08:30:00")
        self.assertEqual(parse_time("2024/3/1 8:30:00").strftime("%Y-%m-%d %H:%M:%S"), "2024-03-01 08:30:00")
        self.assertIsNone(parse_time("2024-13-45 99:99:99"))
        self.assertIsNone(parse_time(""))
        self.assertIsNone(parse_time(None))

    def test_collision_column(self):
        self.assertEqual(COLLISION_COLUMN(5), "5分钟内同时出现的目标号码数量")
        self.assertEqual(COLLISION_COLUMN(30), "30分钟内同时出现的目标号码数量")
        self.assertEqual(COLLISION_COLUMN(5.0), "5分钟内同时出现的目标号码数量")

    def test_merge_column(self):
        self.assertEqual(MERGE_COLUMN, "合并地址写法数")


class EngineTest(unittest.TestCase):
    def test_two_numbers_same_station_hit(self):
        df = make_df([rec("A基站", "2024-03-01 10:00:00", "13800000001"),
                      rec("A基站", "2024-03-01 10:02:00", "13800000002")])
        result = engine.analyze(df, 5, 2)
        self.assertEqual(result.columns, RESULT_COLUMNS)
        self.assertEqual(rows_of(result), [
            ("A基站", 2, "2024-03-01 10:00:00", "13800000001", 1),
            ("A基站", 2, "2024-03-01 10:02:00", "13800000002", 1),
        ])

    def test_single_number_no_output(self):
        df = make_df([rec("A基站", "2024-03-01 10:00:00", "13800000001"),
                      rec("A基站", "2024-03-01 10:00:10", "13800000001")])
        result = engine.analyze(df, 5, 2)
        self.assertEqual(result.height, 0)
        self.assertEqual(result.columns, RESULT_COLUMNS)

    def test_greedy_window_jump_semantics(self):
        df = make_df([rec("A基站", "2024-03-01 10:00:00", "n1"),
                      rec("A基站", "2024-03-01 10:01:00", "n2"),
                      rec("A基站", "2024-03-01 10:09:00", "n1"),
                      rec("A基站", "2024-03-01 10:10:00", "n2")])
        result = engine.analyze(df, 5, 2)
        self.assertEqual(rows_of(result), [
            ("A基站", 2, "2024-03-01 10:00:00", "n1", 1),
            ("A基站", 2, "2024-03-01 10:01:00", "n2", 1),
            ("A基站", 2, "2024-03-01 10:09:00", "n1", 1),
            ("A基站", 2, "2024-03-01 10:10:00", "n2", 1),
        ])

    def test_window_end_is_exclusive(self):
        df = make_df([rec("A基站", "2024-03-01 10:00:00", "n1"),
                      rec("A基站", "2024-03-01 10:05:00", "n2")])
        self.assertEqual(engine.analyze(df, 5, 2).height, 0)
        df2 = make_df([rec("A基站", "2024-03-01 10:00:00", "n1"),
                       rec("A基站", "2024-03-01 10:04:59", "n2")])
        self.assertEqual(engine.analyze(df2, 5, 2).height, 2)

    def test_window_consumes_all_its_records(self):
        df = make_df([rec("A基站", "2024-03-01 10:00:00", "n1"),
                      rec("A基站", "2024-03-01 10:01:00", "n2"),
                      rec("A基站", "2024-03-01 10:04:00", "n3"),
                      rec("A基站", "2024-03-01 10:06:00", "n4")])
        result = engine.analyze(df, 5, 2)
        self.assertEqual(rows_of(result), [
            ("A基站", 3, "2024-03-01 10:00:00", "n1", 1),
            ("A基站", 3, "2024-03-01 10:01:00", "n2", 1),
            ("A基站", 3, "2024-03-01 10:04:00", "n3", 1),
        ])

    def test_two_stations_independent(self):
        df = make_df([rec("A基站", "2024-03-01 10:00:00", "n1"),
                      rec("A基站", "2024-03-01 10:01:00", "n2"),
                      rec("B基站", "2024-03-01 10:00:30", "n1"),
                      rec("B基站", "2024-03-01 10:00:40", "n2")])
        result = engine.analyze(df, 5, 2)
        self.assertEqual(rows_of(result), [
            ("A基站", 2, "2024-03-01 10:00:00", "n1", 1),
            ("B基站", 2, "2024-03-01 10:00:30", "n1", 1),
            ("B基站", 2, "2024-03-01 10:00:40", "n2", 1),
            ("A基站", 2, "2024-03-01 10:01:00", "n2", 1),
        ])

    def test_normalized_station_merges_variants(self):
        # 全角/空白差异由 V1 归一化吸收（写法数 1）；括号详情差异由 V2 归组吸收（写法数 2）
        df = make_df([rec("  济宁　ABC基站  ", "2024-03-01 10:00:00", "n1"),
                      rec("济宁   ABC基站", "2024-03-01 10:01:00", "n2"),
                      rec("济宁 ABC基站(山东省济宁市微山县)", "2024-03-01 10:02:00", "n3")])
        result = engine.analyze(df, 5, 2)
        self.assertEqual(result.height, 3)
        self.assertEqual(set(result["基站地址"].to_list()), {"济宁 ABC基站(山东省济宁市微山县)"})
        self.assertEqual(set(result[MERGE_COLUMN].to_list()), {2})

    def test_sort_count_desc_then_time_asc(self):
        df = make_df([
            rec("S1", "2024-03-01 10:00:00", "n1"),
            rec("S1", "2024-03-01 10:00:10", "n2"),
            rec("S1", "2024-03-01 10:00:20", "n3"),
            rec("S2", "2024-03-01 09:59:00", "n1"),
            rec("S2", "2024-03-01 09:59:30", "n2"),
            rec("S3", "2024-03-01 09:59:00", "n1"),
            rec("S3", "2024-03-01 09:59:30", "n2"),
        ])
        result = engine.analyze(df, 5, 2)
        self.assertEqual(rows_of(result), [
            ("S1", 3, "2024-03-01 10:00:00", "n1", 1),
            ("S1", 3, "2024-03-01 10:00:10", "n2", 1),
            ("S1", 3, "2024-03-01 10:00:20", "n3", 1),
            ("S2", 2, "2024-03-01 09:59:00", "n1", 1),
            ("S3", 2, "2024-03-01 09:59:00", "n1", 1),
            ("S2", 2, "2024-03-01 09:59:30", "n2", 1),
            ("S3", 2, "2024-03-01 09:59:30", "n2", 1),
        ])
        counts = result[COLLISION_COLUMN(5)].to_list()
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_threshold_is_inclusive(self):
        df = make_df([rec("A基站", "2024-03-01 10:00:00", "n1"),
                      rec("A基站", "2024-03-01 10:01:00", "n2")])
        self.assertEqual(engine.analyze(df, 5, 2).height, 2)
        self.assertEqual(engine.analyze(df, 5, 3).height, 0)

    def test_empty_station_dropped_and_counted(self):
        df = make_df([rec("   ", "2024-03-01 10:00:00", "n1"),
                      rec("", "2024-03-01 10:00:05", "n2"),
                      rec("A基站", "2024-03-01 10:00:00", "n1"),
                      rec("A基站", "2024-03-01 10:01:00", "n2")])
        result, stats = engine.analyze_with_stats(df, 5, 2)
        self.assertEqual(stats.dropped_empty_station, 2)
        self.assertEqual(stats.station_groups, 1)
        self.assertEqual(stats.station_groups_after, 1)
        self.assertEqual(stats.result_rows, 2)
        self.assertEqual(result.height, 2)

    def test_empty_input(self):
        result = engine.analyze(make_df([]), 5, 2)
        self.assertEqual(result.height, 0)
        self.assertEqual(result.columns, RESULT_COLUMNS)

    def test_bad_match_mode_rejected(self):
        df = make_df([rec("A基站", "2024-03-01 10:00:00", "n1")])
        with self.assertRaises(ValueError):
            engine.analyze(df, 5, 2, match_mode="很宽松")
        with self.assertRaises(ValueError):
            engine.analyze(make_df([]), 5, 2, match_mode="很宽松")


class EngineMergeTest(unittest.TestCase):
    ROWS = [
        rec("山东金乡曼哈顿1号楼(发现基站经纬度已变更)", "2024-03-01 10:00:00", "n1"),
        rec("山东省济宁市金乡县金乡街道曼哈顿1号楼", "2024-03-01 10:02:00", "n2"),
    ]

    def test_merged_group_reports_longest_display_and_writings(self):
        result, stats = engine.analyze_with_stats(make_df(self.ROWS), 5, 2, match_mode="standard")
        self.assertEqual(stats.station_groups, 2)
        self.assertEqual(stats.station_groups_after, 1)
        self.assertEqual(stats.station_merged_groups, 1)
        self.assertEqual(stats.station_merged_writings, 2)
        self.assertEqual(result.height, 2)
        self.assertEqual(result["基站地址"].to_list(),
                         ["山东金乡曼哈顿1号楼(发现基站经纬度已变更)"] * 2)
        self.assertEqual(result[MERGE_COLUMN].to_list(), [2, 2])

    def test_strict_keeps_them_apart(self):
        result, stats = engine.analyze_with_stats(make_df(self.ROWS), 5, 2, match_mode="strict")
        self.assertEqual(stats.station_groups_after, 2)
        self.assertEqual(stats.station_merged_groups, 0)
        self.assertEqual(result.height, 0)   # 分开后各自只有 1 个号码

    def test_house_number_veto_keeps_apart(self):
        rows = [rec("山东省潍坊市奎文区北斗地理信息产业园1号楼", "2024-03-01 10:00:00", "n1"),
                rec("山东省潍坊市奎文区北斗地理信息产业园11号楼", "2024-03-01 10:01:00", "n2")]
        result = engine.analyze(make_df(rows), 5, 2, match_mode="standard")
        self.assertEqual(result.height, 0)


class ExporterTest(unittest.TestCase):
    def _export_and_read(self, df, minutes=5):
        folder = tempfile.mkdtemp(prefix="collide_")
        target = os.path.join(folder, "out.xlsx")
        exporter.export_result(df, target, minutes, meta={"case": "test"})
        import fastexcel
        frame = fastexcel.read_excel(target).load_sheet(0).to_polars()
        os.replace(target, target + ".done")
        return frame

    def test_five_columns_round_trip(self):
        df = make_df([
            rec("山东省济宁市金乡县金乡街道曼哈顿1号楼", "2024-03-01 10:00:00", "n1"),
            rec("山东省济宁市金乡县金乡街道曼哈顿1号楼", "2024-03-01 10:01:00", "n2"),
        ])
        result = engine.analyze(df, 5, 2, match_mode="standard")
        frame = self._export_and_read(result)
        self.assertEqual(frame.shape, (2, 5))
        self.assertEqual(list(frame.columns), RESULT_COLUMNS)
        self.assertEqual(frame[MERGE_COLUMN].to_list(), [1, 1])
        self.assertEqual(frame["本方号码"].to_list(), ["n1", "n2"])

    def test_four_columns_still_work(self):
        df = pl.DataFrame({
            "基站地址": pl.Series("基站地址", ["A基站"], dtype=pl.Utf8),
            COLLISION_COLUMN(5): pl.Series(COLLISION_COLUMN(5), [3], dtype=pl.Int64),
            "开始时间": pl.Series("开始时间", ["2024-03-01 10:00:00"], dtype=pl.Utf8),
            "本方号码": pl.Series("本方号码", ["n1"], dtype=pl.Utf8),
        })
        frame = self._export_and_read(df)
        self.assertEqual(frame.shape, (1, 4))
        self.assertEqual(list(frame.columns), ["基站地址", COLLISION_COLUMN(5), "开始时间", "本方号码"])

    def test_column_widths_by_semantics(self):
        self.assertEqual(exporter.column_width("基站地址"), 52)
        self.assertEqual(exporter.column_width(COLLISION_COLUMN(5)), 30)
        self.assertEqual(exporter.column_width("开始时间"), 20)
        self.assertEqual(exporter.column_width("本方号码"), 16)
        self.assertEqual(exporter.column_width(MERGE_COLUMN), 18)
        self.assertEqual(exporter.column_width("备注"), exporter.DEFAULT_COL_WIDTH)
        self.assertTrue(exporter.is_number_column(COLLISION_COLUMN(30)))
        self.assertTrue(exporter.is_number_column(MERGE_COLUMN))
        self.assertFalse(exporter.is_number_column("基站地址"))


if __name__ == "__main__":
    unittest.main()
