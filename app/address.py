"""地址清洗与站点模糊归组（V2.0）。

流水线：去括号 -> 归一化 -> 结构化切分（行政区 / 实体 / 数字门牌）
        -> 数字门牌否决 -> 行政区冲突否决 -> 二元组倒排索引 + 长度比预筛
        -> 实体包含 / Dice 判定 -> 并查集（A~B、B~C => A/B/C 同组）。

三档灵敏度只改判定门槛：
    strict   仅去括号后精确比对（等价 V1.0 口径）
    standard 实体包含 + Dice >= 0.86（默认）
    loose    实体包含 + Dice >= 0.78
"""
from __future__ import annotations

import re
import time
import unicodedata
from functools import lru_cache

from .spec import MERGE_COLUMN, normalize_station

__all__ = [
    "MATCH_MODES",
    "DEFAULT_MATCH_MODE",
    "MERGE_COLUMN",
    "MODE_THRESHOLDS",
    "strip_brackets",
    "normalize_address",
    "address_tokens",
    "dice_bigrams",
    "StationGrouper",
    "GroupResult",
]

MATCH_MODES = ("strict", "standard", "loose")
DEFAULT_MATCH_MODE = "standard"

#: 各档位的 Dice 门槛；strict 不做相似度判定（None）。
MODE_THRESHOLDS = {"strict": None, "standard": 0.86, "loose": 0.78}

#: 实体包含判定要求较短一侧（去行政区、去数字后）至少这么长，避免「小区」这类词误合。
MIN_CONTAIN_LEN = 3
#: 包含判定还要求较短一侧占较长一侧的比例不小于该值，
#: 否则「机房无线」「拉远资源点」这类通用后缀会把不同站点串成一片。
CONTAIN_RATIO = 0.7
_CONTAIN_RATIO_TENTHS = int(round(CONTAIN_RATIO * 10))

#: 倒排索引分块上限：出现次数超过该值的二元组太泛，不作为候选来源。
MAX_BUCKET = 800
#: 单个地址最多评估多少个候选，防止个例拖垮整体。
MAX_CANDIDATES = 400
#: 行政区 token 允许向前吞并的最大字符数（「山东省」=2、「夏镇街道」=2、「高新」=2）；
#: 取 3 能覆盖「保税区」这类 3 字地名，又不至于把实体名吞进行政区。
MAX_ADMIN_PREFIX = 3

_OPEN = "（(【[｛{［〔〈《〖"
_CLOSE = "）)】]｝}］〕〉》〗"
_OPEN_SET = frozenset(_OPEN)
_CLOSE_SET = frozenset(_CLOSE)

_PUNCT_MAP = {
    "，": ",", "。": ".", "；": ";", "：": ":", "！": "!", "？": "?",
    "、": ",", "·": " ", "•": " ", "－": "-", "—": "-", "–": "-",
    "～": "~", "＋": "+", "＝": "=", "％": "%", "＃": "#", "＆": "&",
    "／": "/", "＼": "\\", "＊": "*", "＜": "<", "＞": ">",
}
_WS = re.compile(r"\s+")
_ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\ufeff]")
_KEEP_ONLY = re.compile(r"[^0-9A-Za-z\u4e00-\u9fa5]+")

#: 行政区后缀；长的排前面，保证「街道」优先于「街」、「自治区」优先于「区」。
_ADMIN_SUFFIXES = (
    "自治区", "管理区", "开发区", "办事处", "村委会", "街道", "地区", "大道", "社区",
    "省", "市", "县", "区", "镇", "乡", "村", "屯", "旗", "盟", "州", "路", "街", "巷",
)
_ADMIN_RE = re.compile("|".join(_ADMIN_SUFFIXES))
#: 这些字后面的「区 / 市」是实体名的一部分，不当行政区切。
_QU_BLOCK = frozenset("小园校厂矿景郊社老旧街城")
_SHI_BLOCK = frozenset("超城夜门都上市集")

#: 会参与「行政区冲突」否决的层级；路/街/巷不参与，避免同名楼宇被误否决。
_CONFLICT_KINDS = ("办事处", "街道", "社区", "省", "市", "县", "区", "镇", "乡", "村")

#: 数字门牌；单位按长度优先，避免「号楼」被切成「号」。
_NUM_RE = re.compile(
    r"(\d+(?:[-.]\d+)?)(号楼|号院|单元|铺位|层|室|栋|幢|座|号|楼|门|桥|路|巷|弄|组|队|期)"
)
_UNIT_CANON = {
    "号楼": "栋", "栋": "栋", "幢": "栋", "座": "栋", "楼": "栋",
    "号院": "号", "号": "号", "单元": "单元", "层": "层", "室": "室",
    "门": "门", "桥": "桥", "路": "路", "巷": "巷", "弄": "弄",
    "组": "组", "队": "队", "期": "期", "铺位": "铺位",
}
_ENT_RUN = re.compile(r"[A-Za-z]+|\d+|[^A-Za-z\d]+")
_ASCII = re.compile(r"[A-Za-z0-9]")


def strip_brackets(text) -> str:
    """删除括号及其内容：中文全角/英文半角、【】[]｛｝{}、支持嵌套、也处理落单半括号。

    落单的右括号（如「…资源点)」）只丢掉括号字符本身，前面的文字保留；
    只有左括号没有配对时，其后的内容全部按括号详情丢弃。
    """
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return ""
    out = []
    depth = 0
    for ch in text:
        if ch in _OPEN_SET:
            depth += 1
        elif ch in _CLOSE_SET:
            if depth:
                depth -= 1
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def normalize_address(text) -> str:
    """比对口径的归一化：去括号 + 全角转半角(NFKC) + 中文标点统一 + 去空白与标点。"""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return ""
    core = unicodedata.normalize("NFKC", strip_brackets(text))
    core = "".join(_PUNCT_MAP.get(ch, ch) for ch in core)
    core = _ZERO_WIDTH.sub("", core)
    core = _WS.sub("", core)
    return _KEEP_ONLY.sub("", core)


def _admin_blocked(key: str, pos: int, suffix: str) -> bool:
    if pos == 0:
        return False
    prev = key[pos - 1]
    if suffix == "区":
        return prev in _QU_BLOCK
    if suffix == "市":
        return prev in _SHI_BLOCK
    return False


def _admin_spans(key: str) -> list:
    """行政区 span 列表；token = 后缀 + 最多向前 MAX_ADMIN_PREFIX 个字。"""
    spans = []
    prev_end = 0
    pos = 0
    while True:
        match = _ADMIN_RE.search(key, pos)
        if match is None:
            break
        start, suffix = match.start(), match.group(0)
        if _admin_blocked(key, start, suffix):
            pos = start + 1
            continue
        spans.append((max(prev_end, start - MAX_ADMIN_PREFIX), match.end()))
        prev_end = match.end()
        pos = prev_end
    return spans


def _entity_runs(residue: str) -> list:
    """实体 token：把残留串按「字母 / 数字 / 其他」切开，丢掉单字符碎片。"""
    if not residue:
        return []
    return [part for part in _ENT_RUN.findall(residue) if len(part) >= 2]


def _conflict_map(admin) -> dict:
    """把行政区 token 归到层级上：{"市": {"济宁"}, ...}，用于行政区冲突否决。"""
    kinds = {}
    for token in admin:
        for suffix in _CONFLICT_KINDS:
            if token.endswith(suffix) and len(token) > len(suffix):
                kinds.setdefault(suffix, set()).add(token[:-len(suffix)])
                break
    return {kind: frozenset(values) for kind, values in kinds.items()}


@lru_cache(maxsize=262144)
def _split(key: str):
    """把归一化地址切成 (行政区 token 元组, 数字门牌 frozenset, 实体残留串)。"""
    spans = _admin_spans(key)
    admin = tuple(key[start:end] for start, end in spans)
    pieces = []
    prev = 0
    for start, end in spans:
        if start > prev:
            pieces.append(key[prev:start])
        prev = end
    if prev < len(key):
        pieces.append(key[prev:])
    middle = "".join(pieces)
    numbers = []

    def _take(match):
        numbers.append(match.group(1) + _UNIT_CANON.get(match.group(2), match.group(2)))
        return ""

    residue = _NUM_RE.sub(_take, middle)
    return admin, frozenset(numbers), _KEEP_ONLY.sub("", residue)


def address_tokens(text) -> dict:
    """结构化切分：{"admin": set, "entity": set, "numeric": set}。"""
    admin, numbers, residue = _split(normalize_address(text))
    return {"admin": set(admin), "entity": set(_entity_runs(residue)), "numeric": set(numbers)}


def _bigrams(text: str) -> frozenset:
    if not text:
        return frozenset()
    if len(text) < 2:
        return frozenset((text,))
    return frozenset(text[i:i + 2] for i in range(len(text) - 1))


def dice_bigrams(a: str, b: str) -> float:
    """字符二元组 Dice 系数（0~1）；入参请先归一化。"""
    a = a or ""
    b = b or ""
    ba, bb = _bigrams(a), _bigrams(b)
    if not ba and not bb:
        return 1.0 if a == b else 0.0
    return 2.0 * len(ba & bb) / (len(ba) + len(bb))


def _compatible(left: frozenset, right: frozenset) -> bool:
    """两组行政区取值是否相容：「山东」与「山东金乡」相容，「济宁」与「枣庄」冲突。"""
    for one in left:
        for other in right:
            if one == other or one in other or other in one:
                return True
    return False


def _merge_constraints(left: dict, right: dict):
    """合并两组的行政区约束；出现互斥取值就返回 None（该合并被否决）。"""
    if not left:
        return dict(right)
    if not right:
        return dict(left)
    merged = dict(left)
    for kind, values in right.items():
        current = merged.get(kind)
        if current is None:
            merged[kind] = values
        elif _compatible(current, values):
            merged[kind] = current | values
        else:
            return None
    return merged


def _contained(a: str, b: str) -> bool:
    """一方的实体残留串（含其全部实体 token）被另一方包含。"""
    if not a or not b:
        return False
    if a == b:
        return True   # 实体残留完全一致（如重复粘贴行政区前缀的脏值）：同站
    if len(a) > len(b):
        a, b = b, a
    if len(a) < MIN_CONTAIN_LEN:
        return False
    if len(a) * 10 < len(b) * _CONTAIN_RATIO_TENTHS:
        return False
    if a in b:
        return True
    if not _ASCII.search(a):
        return False     # 纯中文残留串切不出更细的实体 token，直接判不包含
    runs = _entity_runs(a)
    if len(runs) < 2:
        return False
    return all(run in b for run in runs)


def _group_key(raw) -> str:
    """归组用的键；去掉括号后什么都不剩的脏数据用 V1 归一化文本自成一组。"""
    key = normalize_address(raw)
    if key:
        return key
    return "\x00" + normalize_station(raw)


def _unique_texts(values) -> list:
    out = []
    seen = set()
    for item in values:
        text = "" if item is None else (item if isinstance(item, str) else str(item))
        if text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


class GroupResult:
    """归组结果：给地址 -> 展示地址 / 写法数，并留出可解释的 labels。"""

    __slots__ = (
        "mode", "groups", "normalized_keys", "merged_groups", "merged_writings", "labels",
        "candidate_pairs", "elapsed", "_key_of_raw", "_display", "_size",
    )

    def __init__(self, mode, display, size, labels, keys, merged_groups,
                 merged_writings, candidate_pairs, elapsed):
        self.mode = mode
        self._display = display
        self._size = size
        self.labels = labels
        #: 合并后的站点组数（= len(labels)）；三档敏感的「合并后站点数」以它为准。
        self.groups = len(labels)
        #: 归一化后有几种不同 key（合并前的写法数，与档位无关）。
        self.normalized_keys = keys
        self.merged_groups = merged_groups
        self.merged_writings = merged_writings
        self.candidate_pairs = candidate_pairs
        self.elapsed = elapsed
        self._key_of_raw = {}

    def _remember(self, mapping):
        self._key_of_raw = mapping
        return self

    def canonical(self, raw) -> str:
        """该地址所属合并组的展示地址（组内最长、含括号详情的那条原始写法）。"""
        text = "" if raw is None else (raw if isinstance(raw, str) else str(raw))
        key = self._key_of_raw.get(text)
        if key is None:
            key = _group_key(text)
        return self._display.get(key, normalize_station(text))

    def size(self, raw) -> int:
        """该地址所属合并组包含的不同原始写法数；1 = 未合并。"""
        text = "" if raw is None else (raw if isinstance(raw, str) else str(raw))
        key = self._key_of_raw.get(text)
        if key is None:
            key = _group_key(text)
        return int(self._size.get(key, 1))

    def summary(self) -> str:
        """一句人话，供日志打印。"""
        return "合并了 %d 组、涉及 %d 种写法（%d 种写法 -> %d 个站点，档位 %s）" % (
            self.merged_groups, self.merged_writings, self.normalized_keys,
            self.groups, self.mode)


class StationGrouper:
    """把基站地址的各种写法合并成站点组。"""

    def __init__(self, mode: str = DEFAULT_MATCH_MODE):
        mode = str(mode or "").strip()
        if mode not in MATCH_MODES:
            raise ValueError("match_mode 必须是 %s 之一，收到 %r" % ("/".join(MATCH_MODES), mode))
        self.mode = mode
        self.threshold = MODE_THRESHOLDS[mode]

    def _same(self, i, j, res, nums, kbgs, rbgs, klens, confs) -> bool:
        """两个归一化 key 是否同站。判定顺序按「便宜的否决先做」排。"""
        if nums[i] != nums[j]:
            return False  # 数字门牌否决：一律不同站（11号楼 vs 1号楼）
        ca, cb = confs[i], confs[j]
        if ca and cb:
            for kind, values in ca.items():
                other = cb.get(kind)
                if other is None or values & other:
                    continue
                if not _compatible(values, other):
                    return False  # 行政区冲突否决：不同市/县/区/街道一律不同站
        ri, rj = res[i], res[j]
        if ri and ri == rj:
            return True   # 实体残留完全一致
        same_entity = not rbgs[i].isdisjoint(rbgs[j])
        if _contained(ri, rj):
            return True   # 实体包含：省略省市前缀 / 括号详情
        if not same_entity:
            return False  # 实体完全不同（只共享行政区）
        li, lj = klens[i], klens[j]
        if not li or not lj:
            return False
        if 2.0 * (li if li < lj else lj) < self.threshold * (li + lj):
            return False  # 长度比预筛：Dice 上界还不够门槛
        bi, bj = kbgs[i], kbgs[j]
        return 2.0 * len(bi & bj) / (len(bi) + len(bj)) >= self.threshold

    def group(self, raw_addresses) -> GroupResult:
        started = time.perf_counter()
        raws = _unique_texts(raw_addresses)
        key_of_raw = {raw: _group_key(raw) for raw in raws}
        keys = sorted(set(key_of_raw.values()))
        count = len(keys)
        if count == 0:
            return GroupResult(self.mode, {}, {}, {}, 0, 0, 0, 0,
                               time.perf_counter() - started)

        res, nums, kbgs, rbgs, klens, confs = [], [], [], [], [], []
        for key in keys:
            admin, numbers, residue = _split(key)
            res.append(residue)
            nums.append(numbers)
            kbgs.append(_bigrams(key))
            rbgs.append(_bigrams(residue))
            klens.append(len(key))
            confs.append(_conflict_map(admin))

        parent = list(range(count))

        def find(node):
            while parent[node] != node:
                parent[node] = parent[parent[node]]
                node = parent[node]
            return node

        #: 每个组（按根记录）已确定的行政区约束，防止不同市/县/村通过「没有行政区」的
        #: 中间地址串成一片（并查集传递合并的过合并风险）。
        group_cons = {idx: confs[idx] for idx in range(count)}

        candidate_pairs = 0
        if self.threshold is not None and count > 1:
            buckets = {}
            for idx in range(count):
                for gram in rbgs[idx]:
                    buckets.setdefault(gram, []).append(idx)
            for idx in range(count):
                own = rbgs[idx]
                if not own:
                    continue
                candidates = set()
                for gram in sorted(own, key=lambda g: len(buckets[g])):
                    bucket = buckets[gram]
                    if len(bucket) > MAX_BUCKET:
                        continue
                    candidates.update(bucket)
                    if len(candidates) >= MAX_CANDIDATES:
                        break
                root = find(idx)
                for other in candidates:
                    if other <= idx:
                        continue
                    root_other = find(other)
                    if root_other == root:
                        continue
                    candidate_pairs += 1
                    if not self._same(idx, other, res, nums, kbgs, rbgs, klens, confs):
                        continue
                    merged = _merge_constraints(group_cons[root], group_cons[root_other])
                    if merged is None:
                        continue  # 组内行政区互斥：不同市级/村级单位不得并组
                    parent[root_other] = root
                    group_cons[root] = merged

        root_of_key = {key: find(idx) for idx, key in enumerate(keys)}
        members = {}
        for raw in raws:
            members.setdefault(root_of_key[key_of_raw[raw]], []).append(raw)

        display, sizes = {}, {}
        labels = {}
        merged_groups = 0
        merged_writings = 0
        for root, group in members.items():
            best = max((len(normalize_station(raw)), raw) for raw in group)[1]
            shown = normalize_station(best)
            display[root] = shown
            sizes[root] = len(group)
            if len(group) > 1:
                merged_groups += 1
                merged_writings += len(group)
            label = shown
            serial = 2
            while label in labels:      # 极端情况下两条不同键的展示地址撞车
                label = "%s｜%d" % (shown, serial)
                serial += 1
            labels[label] = sorted(group)

        key_display = {key: display[root_of_key[key]] for key in keys}
        key_size = {key: sizes[root_of_key[key]] for key in keys}
        result = GroupResult(self.mode, key_display, key_size, labels, count,
                             merged_groups, merged_writings,
                             candidate_pairs, time.perf_counter() - started)
        return result._remember(key_of_raw)
