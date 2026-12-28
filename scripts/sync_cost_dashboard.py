"""Scan radar-agent/runs/**/trace.jsonl and refresh web/cost-dashboard.html."""

from __future__ import annotations

import json
import re
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    runs_dir = root / "runs"
    dashboard_path = root / "web" / "cost-dashboard.html"

    events: list[dict] = []
    trace_files = sorted(runs_dir.rglob("trace.jsonl")) if runs_dir.is_dir() else []
    for path in trace_files:
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                events.append(json.loads(stripped))
            except json.JSONDecodeError:
                continue

    payload = json.dumps(events, ensure_ascii=False, indent=2)
    html = dashboard_path.read_text(encoding="utf-8")
    pattern = re.compile(
        r'(<script type="application/json" id="embedded-traces">\s*).*?(\s*</script>)',
        re.DOTALL,
    )
    updated, count = pattern.subn(lambda m: f"{m.group(1)}{payload}{m.group(2)}", html, count=1)
    if count != 1:
        raise RuntimeError("Could not find #embedded-traces block in cost-dashboard.html")

    dashboard_path.write_text(updated, encoding="utf-8")
    print(f"Synced {len(events)} trace events from {len(trace_files)} files -> {dashboard_path}")


if __name__ == "__main__":
    main()
