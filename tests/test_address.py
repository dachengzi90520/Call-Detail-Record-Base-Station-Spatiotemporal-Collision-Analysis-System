import unittest

from app import address
from app.address import (
    DEFAULT_MATCH_MODE,
    MATCH_MODES,
    MERGE_COLUMN,
    StationGrouper,
    address_tokens,
    dice_bigrams,
    normalize_address,
    strip_brackets,
)


class StripBracketsTest(unittest.TestCase):
    def test_chinese_and_halfwidth(self):
        self.assertEqual(strip_brackets("泊头保安(山东省滨州市沾化区保安村)"), "泊头保安")
        self.assertEqual(strip_brackets("泊头保安（山东省滨州市沾化区保安村）"), "泊头保安")

    def test_all_bracket_kinds(self):
        self.assertEqual(strip_brackets("（全角）【方头】[方角]｛花｝{花2}余下"), "余下")
        self.assertEqual(strip_brackets("A【x】B[x]C｛x｝D{x}E"), "ABCDE")

    def test_nested(self):
        text = "中国山东枣庄实验室味佳乐(山东省枣庄市薛城区临城街道味佳乐(燕山路店))"
        self.assertEqual(strip_brackets(text), "中国山东枣庄实验室味佳乐")

    def test_mixed_nesting(self):
        self.assertEqual(strip_brackets("甲(乙【丙】丁)戊"), "甲戊")

    def test_stray_closing_bracket_keeps_text(self):
        # 真实数据里的脏值：只有右括号
        self.assertEqual(strip_brackets("泊头保安(河北泊头)资源点)"), "泊头保安资源点")
        self.assertEqual(strip_brackets("资源点)"), "资源点")

    def test_unclosed_opening_drops_rest(self):
        self.assertEqual(strip_brackets("泊头保安(山东省滨州"), "泊头保安")

    def test_empty_inputs(self):
        self.assertEqual(strip_brackets(None), "")
        self.assertEqual(strip_brackets(""), "")
        self.assertEqual(strip_brackets("(只在括号里)"), "")
        self.assertEqual(strip_brackets(12345), "12345")


class NormalizeAddressTest(unittest.TestCase):
    def test_fullwidth_and_whitespace(self):
        self.assertEqual(normalize_address("　山东　省（济宁）市ＡＢＣ"), "山东省市ABC")
        self.assertEqual(normalize_address("  济宁　市   区\t基站 "), "济宁市区基站")

    def test_punctuation_removed(self):
        self.assertEqual(normalize_address("A-B_C.D/E"), "ABCDE")
        self.assertEqual(normalize_address("曼哈顿，广场。1号楼"), "曼哈顿广场1号楼")

    def test_brackets_dropped_first(self):
        self.assertEqual(normalize_address("泊头保安(山东省滨州市沾化区保安村)"),
                         normalize_address("泊头保安"))

    def test_empty(self):
        self.assertEqual(normalize_address(None), "")
        self.assertEqual(normalize_address("（全在括号里）"), "")


class TokensTest(unittest.TestCase):
    def test_tokens_split(self):
        tokens = address_tokens("山东省济宁市金乡县金乡街道曼哈顿11号楼301室")
        self.assertIn("山东省", tokens["admin"])
        self.assertIn("济宁市", tokens["admin"])
        self.assertIn("曼哈顿", tokens["entity"])
        self.assertEqual(tokens["numeric"], {"11栋", "301室"})

    def test_key_returns_three_sets(self):
        tokens = address_tokens("泊头保安")
        self.assertEqual(set(tokens), {"admin", "entity", "numeric"})
        for value in tokens.values():
            self.assertIsInstance(value, set)

    def test_numeric_unit_canonical(self):
        self.assertEqual(address_tokens("1号楼")["numeric"], address_tokens("1栋")["numeric"])
        self.assertNotEqual(address_tokens("1号楼")["numeric"], address_tokens("11号楼")["numeric"])

    def test_entity_name_not_eaten_by_qu(self):
        # 「小区」的「区」不是行政区，实体名要留下
        self.assertIn("曼哈顿小区", address_tokens("济宁市金乡县曼哈顿小区1号楼")["entity"])
        # 「超市」的「市」同理
        self.assertIn("创业超市", address_tokens("山东省济宁市微山县班村创业超市")["entity"])


class DiceTest(unittest.TestCase):
    def test_identical(self):
        self.assertEqual(dice_bigrams("曼哈顿广场", "曼哈顿广场"), 1.0)

    def test_disjoint(self):
        self.assertEqual(dice_bigrams("abc", "xyz"), 0.0)

    def test_both_empty(self):
        self.assertEqual(dice_bigrams("", ""), 1.0)
        self.assertEqual(dice_bigrams("", "曼哈顿"), 0.0)

    def test_beidou_high_similarity(self):
        a = normalize_address("山东省潍坊市奎文区北斗地理信息产业园1号楼")
        b = normalize_address("山东省潍坊市奎文区北斗地理信息产业园11号楼")
        self.assertGreater(dice_bigrams(a, b), 0.95)

    def test_manhattan_low_similarity(self):
        a = normalize_address("山东金乡曼哈顿1号楼")
        b = normalize_address("山东省济宁市金乡县金乡街道曼哈顿1号楼")
        self.assertLess(dice_bigrams(a, b), 0.86)


def merged(a, b, mode=DEFAULT_MATCH_MODE):
    return StationGrouper(mode).group([a, b]).groups == 1


class ConstantsTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(MATCH_MODES, ("strict", "standard", "loose"))
        self.assertEqual(DEFAULT_MATCH_MODE, "standard")
        self.assertEqual(MERGE_COLUMN, "合并地址写法数")
        self.assertIs(address.MERGE_COLUMN, MERGE_COLUMN)

    def test_bad_mode(self):
        with self.assertRaises(ValueError):
            StationGrouper("模糊")


class SameStationTest(unittest.TestCase):
    def test_omitted_province_prefix(self):
        # ★ 硬门槛：Dice 只有 0.538，只能靠实体包含判上
        self.assertTrue(merged("山东金乡曼哈顿1号楼", "山东省济宁市金乡县金乡街道曼哈顿1号楼"))

    def test_bracket_detail_only(self):
        self.assertTrue(merged("泊头保安", "泊头保安(山东省滨州市沾化区保安村)"))

    def test_duplicated_admin_prefix(self):
        # 真实脏值：行政区前缀被重复粘贴
        self.assertTrue(merged("山东省德州市齐河县晏城街道办事处谭策屯村东面",
                              "山东省德州市齐河县山东省德州市齐河县晏城街道办事处谭策屯村东面"))

    def test_different_house_number_never_merges(self):
        # ★ 硬门槛：Dice 0.976 也必须被数字门牌否决
        a = "山东省潍坊市奎文区北斗地理信息产业园1号楼"
        b = "山东省潍坊市奎文区北斗地理信息产业园11号楼"
        self.assertGreater(dice_bigrams(normalize_address(a), normalize_address(b)), 0.95)
        for mode in MATCH_MODES:
            self.assertFalse(merged(a, b, mode), "档位 %s 不应合并 1号楼/11号楼" % mode)

    def test_word_order(self):
        self.assertTrue(merged("曼哈顿广场1号楼", "1号楼曼哈顿广场"))

    def test_suffix_only(self):
        self.assertTrue(merged("潍坊奎文南大街社区10号楼微站资源点", "潍坊奎文南大街社区10号楼微站"))

    def test_different_entity_not_merged(self):
        self.assertFalse(merged("山东省济宁市金乡县万达广场1号楼", "山东省济宁市金乡县曼哈顿广场1号楼"))

    def test_different_station_not_merged(self):
        self.assertFalse(merged("小泊头北高(山东省滨州市无棣县北高家庄村)",
                               "无棣小泊头大田庄(山东省滨州市无棣县车泊路好日子超市)"))

    def test_cross_city_same_building_vetoed(self):
        # 行政区冲突否决：不同市的同名楼宇不合并
        self.assertFalse(merged("山东省枣庄市薛城区曼哈顿1号楼", "山东省济宁市金乡县曼哈顿1号楼"))

    def test_numeric_unit_synonym(self):
        self.assertTrue(merged("济宁市金乡县曼哈顿1号楼", "济宁市金乡县曼哈顿1栋"))


class GroundTruthTest(unittest.TestCase):
    """独立验收标准答案（8 条）在标准档必须全对。"""

    CASES = [
        ("山东金乡曼哈顿1号楼", "山东省济宁市金乡县金乡街道曼哈顿1号楼", True),
        ("泊头保安", "泊头保安(山东省滨州市沾化区保安村)", True),
        ("山东省德州市齐河县晏城街道办事处谭策屯村东面",
         "山东省德州市齐河县山东省德州市齐河县晏城街道办事处谭策屯村东面", True),
        ("山东省潍坊市奎文区北斗地理信息产业园1号楼",
         "山东省潍坊市奎文区北斗地理信息产业园11号楼", False),
        ("小泊头北高(山东省滨州市无棣县北高家庄村)",
         "无棣小泊头大田庄(山东省滨州市无棣县车泊路好日子超市)", False),
        ("滨州市滨城区单寺镇北贾村西(山东省滨城区秦皇台乡019乡道)",
         "滨州市滨城区单寺镇北贾村西(山东省滨城区马坊村)", True),
        ("曼哈顿广场1号楼", "1号楼曼哈顿广场", True),
        ("潍坊奎文南大街社区10号楼微站资源点", "潍坊奎文南大街社区10号楼微站", True),
    ]

    def test_standard_matches_ground_truth(self):
        grouper = StationGrouper("standard")
        for index, (a, b, expect) in enumerate(self.CASES, start=1):
            with self.subTest(case=index):
                self.assertEqual(grouper.group([a, b]).groups == 1, expect)

    def test_strict_only_merges_bracket_variants(self):
        grouper = StationGrouper("strict")
        results = [bool(grouper.group([a, b]).groups == 1) for a, b, _expect in self.CASES]
        self.assertEqual(results, [False, True, False, False, False, True, False, False])


class SensitivityTest(unittest.TestCase):
    """同一组数据上三档给出不同结果。"""

    STRICT_PAIR = ("山东金乡曼哈顿1号楼", "山东省济宁市金乡县金乡街道曼哈顿1号楼")
    DICE_PAIR = ("济宁市金乡县春天花园东门1号楼", "济宁市金乡县春天花园西门1号楼")

    def test_three_modes_differ(self):
        strict = StationGrouper("strict").group([self.STRICT_PAIR[0], self.STRICT_PAIR[1]]).groups
        standard = StationGrouper("standard").group([self.STRICT_PAIR[0], self.STRICT_PAIR[1]]).groups
        self.assertEqual(strict, 2)
        self.assertEqual(standard, 1)

    def test_dice_threshold_separates_standard_and_loose(self):
        a, b = self.DICE_PAIR
        score = dice_bigrams(normalize_address(a), normalize_address(b))
        self.assertGreaterEqual(score, 0.78)
        self.assertLess(score, 0.86)
        for mode in MATCH_MODES:
            got = StationGrouper(mode).group([a, b]).groups
            with self.subTest(mode=mode):
                self.assertEqual(got, 1 if mode == "loose" else 2)

    def test_strict_equals_exact_after_strip(self):
        a = "山东省济宁市微山县昭阳街道南外环10号"
        b = "山东省济宁市微山县昭阳街道南外环10号(发现基站经纬度已变更，地址名称可能与实际不符)"
        self.assertTrue(merged(a, b, "strict"))
        self.assertEqual(StationGrouper("strict").group(["甲基站", "乙基站"]).groups, 2)


class UnionFindTransitivityTest(unittest.TestCase):
    def test_a_b_c_chain(self):
        # A~B 靠包含、B~C 靠包含，A 与 C 直接比较并不相似，仍要同组
        a = "金乡街道曼哈顿1号楼"
        b = "山东省济宁市金乡县曼哈顿1号楼"
        c = "济宁金乡曼哈顿1号楼"
        grouper = StationGrouper("standard")
        self.assertTrue(grouper.group([a, b]).groups == 1)
        self.assertTrue(grouper.group([b, c]).groups == 1)
        result = grouper.group([a, b, c])
        self.assertEqual(result.groups, 1)
        self.assertEqual(result.merged_groups, 1)
        self.assertEqual(result.merged_writings, 3)
        self.assertEqual(len(result.labels), 1)

    def test_two_clusters_at_once(self):
        result = StationGrouper("standard").group([
            "山东金乡曼哈顿1号楼",
            "山东省济宁市金乡县金乡街道曼哈顿1号楼",
            "山东金乡金城小区1号楼",
            "山东省济宁市金乡县金乡街道金城小区1号楼",
        ])
        self.assertEqual(result.groups, 2)
        self.assertEqual(result.merged_groups, 2)
        self.assertEqual(result.normalized_keys, 4)


class GroupResultTest(unittest.TestCase):
    def test_canonical_and_size(self):
        short = "泊头保安"
        long_ = "泊头保安(山东省滨州市沾化区保安村)"
        result = StationGrouper("standard").group([short, long_])
        self.assertEqual(result.size(short), 2)
        self.assertEqual(result.size(long_), 2)
        self.assertEqual(result.canonical(short), result.canonical(long_))
        # 展示取信息最全（最长、含括号详情）的那条
        self.assertEqual(result.canonical(short), long_)

    def test_singleton_size_is_one(self):
        result = StationGrouper("standard").group(["甲基站", "乙基站"])
        self.assertEqual(result.size("甲基站"), 1)
        self.assertEqual(result.canonical("甲基站"), "甲基站")
        self.assertEqual(result.groups, 2)
        self.assertEqual(result.merged_groups, 0)
        self.assertEqual(result.merged_writings, 0)
        self.assertEqual(result.labels, {"甲基站": ["甲基站"], "乙基站": ["乙基站"]})

    def test_groups_depend_on_mode(self):
        raws = ["山东金乡曼哈顿1号楼", "山东省济宁市金乡县金乡街道曼哈顿1号楼"]
        strict = StationGrouper("strict").group(raws)
        standard = StationGrouper("standard").group(raws)
        self.assertEqual(strict.groups, 2)
        self.assertEqual(standard.groups, 1)
        self.assertEqual(strict.normalized_keys, standard.normalized_keys)

    def test_canonical_for_unknown_raw(self):
        result = StationGrouper("standard").group(["甲基站"])
        self.assertEqual(result.canonical("没登记过的站"), "没登记过的站")
        self.assertEqual(result.size("没登记过的站"), 1)

    def test_duplicate_input_counted_once(self):
        result = StationGrouper("standard").group(["甲基站", "甲基站", " 甲基站 "])
        self.assertEqual(result.normalized_keys, 1)
        self.assertEqual(result.size("甲基站"), 2)   # 两种写法：甲基站 / " 甲基站 "

    def test_summary_line(self):
        result = StationGrouper("standard").group(["山东金乡曼哈顿1号楼",
                                                   "山东省济宁市金乡县金乡街道曼哈顿1号楼"])
        self.assertIn("合并了 1 组", result.summary())
        self.assertIn("standard", result.summary())

    def test_empty_input(self):
        result = StationGrouper("standard").group([])
        self.assertEqual(result.groups, 0)
        self.assertEqual(result.labels, {})
        self.assertEqual(result.merged_groups, 0)


if __name__ == "__main__":
    unittest.main()
