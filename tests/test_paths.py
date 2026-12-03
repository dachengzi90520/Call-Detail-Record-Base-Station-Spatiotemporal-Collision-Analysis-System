import os
import re
import shutil
import unittest
from datetime import datetime
from unittest import mock

from app import paths

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH_ROOT = os.path.join(PROJECT_ROOT, ".tmp", "test_scratch")
STAMP_RE = re.compile(r"^话单碰撞分析_\d{8}_\d{6}\.xlsx$")


def make_scratch(tag):
    """在项目内做替身目录（沙箱下 TEMP 不一定可写）。"""
    os.makedirs(SCRATCH_ROOT, exist_ok=True)
    path = os.path.join(SCRATCH_ROOT, tag)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)
    return path


def probe_leftovers(folder):
    found = []
    for name in os.listdir(folder):
        if name.endswith(paths.PROBE_SUFFIX):
            found.append(name)
    return found


class ProbeTest(unittest.TestCase):
    def setUp(self):
        self.dir = make_scratch("paths_probe")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_probe_suffix_constant(self):
        self.assertEqual(paths.PROBE_SUFFIX, ".write_probe")

    def test_creates_missing_dir_and_removes_probe_file(self):
        target = os.path.join(self.dir, "新建的目录")
        self.assertFalse(os.path.isdir(target))
        self.assertTrue(paths.is_writable_dir(target))
        self.assertTrue(os.path.isdir(target))
        self.assertEqual(probe_leftovers(target), [])

    def test_unwritable_returns_false_not_raise(self):
        blocker = os.path.join(self.dir, "这是文件不是目录")
        open(blocker, "w", encoding="utf-8").close()
        self.assertFalse(paths.is_writable_dir(os.path.join(blocker, "子目录")))
        self.assertFalse(paths.is_writable_dir(blocker))
        self.assertFalse(paths.is_writable_dir(""))

    def test_failure_reason_is_human_readable(self):
        blocker = os.path.join(self.dir, "文件")
        open(blocker, "w", encoding="utf-8").close()
        writable, reason = paths._probe_dir(blocker)
        self.assertFalse(writable)
        self.assertIn("不是文件夹", reason)


class CandidateTest(unittest.TestCase):
    def test_preferred_comes_first(self):
        preferred = os.path.join(PROJECT_ROOT, "用户指定目录")
        folders = paths.candidate_output_dirs(preferred)
        self.assertEqual(folders[0], os.path.abspath(preferred))
        self.assertEqual(len(folders), len(set(os.path.normcase(p) for p in folders)))

    def test_default_order_follows_contract(self):
        with mock.patch.dict(os.environ, {"TEMP": r"C:\tmp_temp", "TMP": r"C:\tmp_temp",
                                          "USERPROFILE": r"C:\Users\tester"}, clear=False):
            folders = paths.candidate_output_dirs()
            program = os.path.join(paths.program_dir(), paths.RESULT_FOLDER)
            expected = [
                program,
                os.path.join(paths.current_dir(), paths.RESULT_FOLDER),
                os.path.join(r"C:\tmp_temp", paths.APP_FOLDER),
                os.path.join(r"C:\Users\tester", "Documents", paths.APP_FOLDER),
                os.path.join(r"C:\Users\tester", "Desktop", paths.APP_FOLDER),
            ]
            ordered = []
            seen = set()
            for item in expected:
                key = os.path.normcase(os.path.abspath(item))
                if key in seen:
                    continue
                seen.add(key)
                ordered.append(os.path.abspath(item))
            self.assertEqual(folders, ordered)
            self.assertEqual(os.path.normcase(folders[0]), os.path.normcase(program))

    def test_duplicate_candidates_collapse(self):
        same = os.path.join(paths.program_dir(), paths.RESULT_FOLDER)
        folders = paths.candidate_output_dirs(same)
        self.assertEqual(os.path.normcase(folders[0]), os.path.normcase(same))
        self.assertEqual(sum(1 for item in folders
                             if os.path.normcase(item) == os.path.normcase(same)), 1)

    def test_program_dir_is_project_root_for_source_run(self):
        if getattr(__import__("sys"), "frozen", False):
            self.skipTest("冻结运行取的是 exe 所在目录")
        self.assertEqual(os.path.normcase(paths.program_dir()),
                         os.path.normcase(PROJECT_ROOT))


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.dir = make_scratch("paths_resolve")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_writable_preferred_wins(self):
        chosen, rejected = paths.resolve_output_dir(preferred=self.dir)
        self.assertEqual(os.path.normcase(chosen), os.path.normcase(os.path.abspath(self.dir)))
        self.assertEqual(rejected, [])

    def test_all_unwritable_raises_oserror(self):
        with mock.patch.object(paths, "_probe_dir", return_value=(False, "写入探测文件被拒绝")):
            with self.assertRaises(OSError) as caught:
                paths.resolve_output_dir()
        self.assertTrue(str(caught.exception).startswith(paths.NO_DIRECTORY_MESSAGE))

    def test_rejected_dirs_are_reported_with_reasons(self):
        preferred = os.path.join(self.dir, "被拦目录")

        def fake_probe(folder):
            if paths.same_path(folder, preferred):
                return False, "写入探测文件被拒绝：[Errno 13] Permission denied"
            return True, ""

        with mock.patch.object(paths, "_probe_dir", side_effect=fake_probe):
            chosen, rejected = paths.resolve_output_dir(preferred=preferred)
        self.assertEqual(len(rejected), 1)
        self.assertEqual(os.path.normcase(rejected[0][0]), os.path.normcase(os.path.abspath(preferred)))
        self.assertIn("Permission denied", rejected[0][1])
        self.assertEqual(os.path.normcase(chosen),
                         os.path.normcase(paths.candidate_output_dirs(preferred)[1]))

    def test_resolve_leaves_no_probe_files(self):
        paths.resolve_output_dir(preferred=self.dir)
        self.assertEqual(probe_leftovers(self.dir), [])


class DefaultPathTest(unittest.TestCase):
    def test_timestamp_filename_format(self):
        with mock.patch.object(paths, "_probe_dir", return_value=(True, "")):
            result = paths.default_output_path()
        name = os.path.basename(result)
        self.assertRegex(name, STAMP_RE)
        stamp = name[len(paths.RESULT_PREFIX) + 1:-len(paths.TARGET_SUFFIX)]
        self.assertEqual(datetime.strptime(stamp, "%Y%m%d_%H%M%S").strftime("%Y%m%d_%H%M%S"), stamp)
        self.assertEqual(os.path.normcase(os.path.dirname(result)),
                         os.path.normcase(paths.candidate_output_dirs()[0]))

    def test_preferred_folder_is_used(self):
        folder = make_scratch("paths_default")
        try:
            result = paths.default_output_path(preferred=folder)
            self.assertEqual(os.path.normcase(os.path.dirname(result)), os.path.normcase(folder))
            self.assertRegex(os.path.basename(result), STAMP_RE)
        finally:
            shutil.rmtree(folder, ignore_errors=True)


class EnsureTargetTest(unittest.TestCase):
    def setUp(self):
        self.dir = make_scratch("paths_target")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_writable_parent_keeps_target(self):
        target = os.path.join(self.dir, "我选的名字.xlsx")
        self.assertEqual(paths.ensure_writable_target(target), os.path.abspath(target))

    def test_unwritable_parent_falls_back_to_default(self):
        blocked = os.path.join(self.dir, "被拦目录")
        target = os.path.join(blocked, "我选的名字.xlsx")

        def fake_probe(folder):
            if paths.same_path(folder, blocked):
                return False, "写入探测文件被拒绝：[Errno 13] Permission denied"
            return True, ""

        with mock.patch.object(paths, "_probe_dir", side_effect=fake_probe):
            result = paths.ensure_writable_target(target)
        self.assertNotEqual(os.path.normcase(os.path.dirname(result)), os.path.normcase(blocked))
        self.assertEqual(os.path.normcase(os.path.dirname(result)),
                         os.path.normcase(paths.candidate_output_dirs()[0]))
        self.assertRegex(os.path.basename(result), STAMP_RE)

    def test_empty_target_gets_default(self):
        with mock.patch.object(paths, "_probe_dir", return_value=(True, "")):
            result = paths.ensure_writable_target("")
        self.assertRegex(os.path.basename(result), STAMP_RE)


class DescribeTest(unittest.TestCase):
    def test_known_folders_get_chinese_labels(self):
        self.assertEqual(paths.describe_dir(paths.desktop_dir()), "桌面")
        self.assertEqual(paths.describe_dir(paths.documents_dir()), "文档")
        self.assertEqual(paths.describe_dir(paths.program_dir()), "程序所在目录")
        self.assertEqual(paths.describe_dir(paths.temp_dir()), "临时目录")

    def test_fallback_note_mentions_rejected_and_chosen(self):
        note = paths.fallback_note(paths.desktop_dir(),
                                   "写入探测文件被拒绝：[Errno 13] Permission denied",
                                   r"C:\tools\碰撞结果")
        self.assertIn("桌面", note)
        self.assertIn("Permission denied", note)
        self.assertIn(r"C:\tools\碰撞结果", note)


if __name__ == "__main__":
    unittest.main()
