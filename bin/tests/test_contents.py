"""Inspect navigation against real source inputs without typesetting any book."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pipeline
from storage import read_json


@unittest.skipUnless(shutil.which('lua'), 'Lua is unavailable')
class ContentsTests(unittest.TestCase):
    def inspect(self, directory, path):
        script = r'''
local contents = dofile(arg[1])
local tree = contents.read(arg[2])
assert(#tree.chapters > 0)
local targets = {tableofcontents = true}
for _, section in ipairs(tree.sections) do targets[section.target] = true end
for _, chapter in ipairs(tree.chapters) do
    assert(targets[chapter.parent], "Missing chapter parent: " .. chapter.ref)
    assert(tree.byref[chapter.ref] == chapter, "Duplicate chapter target: " .. chapter.ref)
end
local top = #tree.sections > 0 and #tree.sections or #tree.chapters
assert(top <= 80, "Unmanageable top-level contents")
local emitted = {}
tex = {sprint = function(s) emitted[#emitted + 1] = s end}
contents.current = tree
contents.contents()
for _, chapter in ipairs(tree.chapters) do contents.heading(chapter.ref) end
assert(#emitted > 0)
print(#tree.chapters, top)
'''
        with tempfile.NamedTemporaryFile(mode='w', suffix='.lua') as script_file:
            script_file.write(script)
            script_file.flush()
            output = subprocess.check_output([
                'lua', script_file.name, str(pipeline.HERE / 'bin/shared/contents.lua'), path,
            ], cwd=directory, text=True)
        return tuple(map(int, output.split()))

    def test_all_books_and_selected_print_volumes_link_only_to_their_own_chapters(self):
        for book in pipeline.CATALOG:
            directory = pipeline.HERE / book['id']
            volumes = read_json(directory / 'volumes.json')
            with self.subTest(book=book['id']):
                count, _ = self.inspect(directory, 'content.tex')
                self.assertEqual(count, sum(len(v['chapters']) for v in volumes))
            for volume in volumes:
                with self.subTest(book=book['id'], volume=volume['number']):
                    count, _ = self.inspect(directory, volume['content'])
                    self.assertEqual(count, len(volume['chapters']))

    def test_multiple_chapters_in_one_input_and_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'content.tex').write_text(
                '% \\Chapter{Ignored}\n\\Chapter{1}\n\\Chapter{2}\n')
            self.assertEqual(self.inspect(directory, 'content.tex'), (2, 2))


if __name__ == '__main__':
    unittest.main()
