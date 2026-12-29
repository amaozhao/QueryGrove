"""Build a single discoverable skill; never include a working site's data."""
from pathlib import Path
from tempfile import TemporaryDirectory
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = {".py",".md",".mjs",".js",".json",".yaml",".html",".txt"}


def payload():
    files = [Path("SKILL.md"),Path("LICENSE"),Path("agents/openai.yaml")]
    for group in ("examples","scripts","references","modules"):
        for f in (ROOT/group).rglob("*"):
            if "__pycache__" in f.parts and not f.is_symlink():
                continue
            relative=f.relative_to(ROOT)
            if f.is_symlink() or any(s.startswith(".") for s in relative.parts):
                raise ValueError(f"Review unexpected entry: {relative}")
            if f.is_dir():
                continue
            if (f.suffix not in ALLOWED and f.name!="LICENSE") or f.name=="SKILL.md" or f.stem in {
                    "credentials","auth","token","credentials_backup","search","private","config","profile"}:
                raise ValueError(f"Review unexpected resource: {relative}")
            files.append(relative)
    for f in files:
        if not (ROOT/f).is_file() or (ROOT/f).is_symlink():
            raise ValueError(f"Invalid file: {f}")
    return sorted(files)


def main():
    dist=ROOT/"dist"
    dist.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=dist) as tmp:
        archive=Path(tmp)/"querygrove.zip"
        files=payload()
        with zipfile.ZipFile(archive,"w") as z:
            for f in files:
                item=zipfile.ZipInfo("querygrove/"+f.as_posix(),(2026,1,1,0,0,0))
                item.external_attr=0o100644<<16
                z.writestr(item,(ROOT/f).read_bytes(),compress_type=zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(archive) as z:
            if z.testzip() or any(z.read("querygrove/"+f.as_posix())!=(ROOT/f).read_bytes() for f in files):
                raise ValueError("Archive verification failed")
        archive.replace(dist/archive.name)
        print(len(files),"files verified")


if __name__=="__main__":
    main()
