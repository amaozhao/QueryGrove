"""Local QueryGrove launcher. Only explicit read operations can contact sites."""
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / "modules" / "audit"
TOOLS = {
    name: (ROOT / "scripts" / (name + ".py"), "local")
    for name in ("discover", "signals", "intent", "gsc", "opportunities", "score",
                 "editorial", "planning", "impact", "market")
}
TOOLS.update({
    "crawl": (AUDIT / "local/audit/scripts/crawl.py", "audit"),
    "bundle": (AUDIT / "local/audit/scripts/build_bundle.py", "audit"),
    "weekly": (AUDIT / "scripts/weekly_scoreboard.py", "gsc"),
    "watch": (AUDIT / "scripts/watch_guardrail.py", "gsc"),
    "marketing": (ROOT / "modules/marketing/locate.py", "local"),
})
GUIDES = {
    "operations": "references/operations.md",
    "querygrove": "references/research.md", "self-driving-seo": "modules/audit/guide.md",
    "optimize-site-page": "modules/page/guide.md", "add-blog": "modules/blog/guide.md",
    "wp-content-api": "modules/wordpress/guide.md", "marketing-skills": "modules/marketing/guide.md"
}


def interpreter(runtime):
    if runtime == "local":
        return Path(sys.executable)
    path = Path.home()/".local/share/self-driving-seo"/runtime/".venv/bin/python"
    return Path(os.environ.get("QUERYGROVE_"+runtime.upper()+"_PYTHON", str(path))).expanduser()


def describe():
    return {"guides": {key: {"path":str(ROOT/file), "present":(ROOT/file).is_file()}
                       for key,file in GUIDES.items()},
            "tools": {key: {"script":str(path.relative_to(ROOT)), "present":path.is_file(),
                             "runtime":runtime, "interpreter_found":interpreter(runtime).is_file()}
                      for key,(path,runtime) in TOOLS.items()}}


def launch(args):
    if not args or args[0] in ("list", "--help", "-h"):
        print(json.dumps(describe(),ensure_ascii=False,indent=2))
        return 0
    if args[0] == "guide":
        if len(args)!=2 or args[1] not in GUIDES:
            raise ValueError("Use guide with a name from list.")
        print((ROOT/GUIDES[args[1]]).read_text(encoding="utf-8"))
        return 0
    online = args[0]=="--online"
    if online:
        args = args[1:]
    if not args or args[0] not in TOOLS:
        raise ValueError("Unknown tool. See list. CMS actions require the applicable project guide.")
    tool, rest = args[0], args[1:]
    script, runtime = TOOLS[tool]
    if tool=="gsc" and rest and rest[0] in ("login","sites","query","report","inspect"):
        runtime="gsc"
        if not online and rest[1:] not in (["--help"],["-h"]):
            raise ValueError("Google account access needs --online. Local: gsc export / gsc review.")
    if not online and rest not in (["--help"],["-h"]):
        if tool == "crawl" or (tool=="watch" and "--dry-run" not in rest):
            raise ValueError("This operation reads the network. Check scope before using --online.")
    python = interpreter(runtime)
    if not python.is_file():
        raise ValueError(f"Missing {runtime} interpreter. Set QUERYGROVE_{runtime.upper()}_PYTHON or use local exports.")
    if not script.is_file():
        raise ValueError("Tool missing from this installation. Verify the package.")
    # Keep interpreter dependencies local to the selected operation.
    return subprocess.call([str(python), "-B", str(script), *rest])


if __name__ == "__main__":
    try:
        sys.exit(launch(sys.argv[1:]))
    except (ValueError,OSError) as exc:
        sys.exit(str(exc))
