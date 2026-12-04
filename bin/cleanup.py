"""Remove reproducible artifacts, preserving every editorial/source layer."""
from pathlib import Path
import shutil


def remove(path):
    path = Path(path)
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    else:
        return
    print(f'clean: removed {path}', flush=True)


def clean(directory, all_outputs=False):
    directory = Path(directory)
    remove(directory / 'build')
    if not all_outputs:
        return
    for name in ('master.pdf', 'master-bw.pdf', 'cover.pdf', 'cover-bw.pdf',
                 'build-report.json', 'build-report.json.gz'):
        remove(directory / name)
    # These directories are reserved for final artifacts and tool reports.
    # Retain README files, .gitkeep, and any other unrecognized files.
    extensions = {'.pdf', '.epub', '.png', '.jpg', '.jpeg', '.json', '.txt', '.html'}
    for name in ('pdf', 'ebook', 'pub/kdp', 'pub/lulu'):
        root = directory / name
        for path in sorted(root.rglob('*')) if root.is_dir() and not root.is_symlink() else []:
            logical = path.with_suffix('') if path.suffix == '.gz' else path
            if path.is_file() and logical.suffix.lower() in extensions:
                remove(path)
        if root.is_symlink():
            remove(root)
