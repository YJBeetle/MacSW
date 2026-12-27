"""Compose the MacSW guide from the pinned wheel, then verify the shipped copy."""
import argparse
from pathlib import Path
import re
import shutil
from urllib.parse import unquote, urlsplit

LOCAL = Path("references/local-connection.md")
ROOT = Path(__file__).resolve().parents[1]
PLATFORM = ROOT / "resources/skills/macsw"


def documents(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Invalid skill directory: {root}")
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Symlink in skill: {path}")
        if path.is_file() and path.suffix == ".md":
            yield path.relative_to(root), path


def sources(shared, platform=PLATFORM):
    result = {name: path for name, path in documents(shared)
              if name.parts[0] in ("references", "workflows")}
    result.update(documents(platform))
    if LOCAL in result:
        raise ValueError("User connection settings cannot ship in the App")
    return result


def check_links(root):
    files = {p.resolve(): p.read_text(encoding="utf-8") for _, p in documents(root)}
    for path, text in files.items():
        for link in re.findall(r"\]\(([^)\s]+)\)", text):
            url = urlsplit(link)
            if url.scheme in ("http", "https", "mailto"):
                continue
            target = (path.parent / unquote(url.path)).resolve() if url.path else path
            if url.scheme or url.netloc or target not in files:
                raise ValueError(f"Broken skill link in {path.name}: {link}")
            if url.fragment:
                headings = re.findall(r"^#{1,6}\s+(.+)$", files[target], re.M)
                anchors = {re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in headings}
                if unquote(url.fragment) not in anchors:
                    raise ValueError(f"Broken skill anchor in {path.name}: {link}")


def compose(shared, destination, *, verify=False):
    expected = sources(shared)
    if not verify:
        destination.mkdir(parents=True, exist_ok=False)
        for name, source in expected.items():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    actual = dict(documents(destination))
    if set(actual) != set(expected):
        raise ValueError(f"MacSW skill inventory mismatch: {set(actual) ^ set(expected)}")
    for name, source in expected.items():
        if not source.stat().st_size or actual[name].read_bytes() != source.read_bytes():
            raise ValueError(f"Incorrect MacSW skill file: {name}")
    check_links(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shared", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    compose(args.shared, args.destination, verify=args.verify)
