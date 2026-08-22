import argparse
import json
from pathlib import Path
from typing import Any, Dict, Iterable, Optional


def _load_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _iter_trace_files(trace_dir: Path) -> Iterable[Path]:
    if not trace_dir.exists():
        return []
    return sorted(trace_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)


def _find_event(trace: Dict[str, Any], name: str) -> Optional[Dict[str, Any]]:
    for event in trace.get("events", []) or []:
        if event.get("name") == name:
            return event
    return None


def _export_record(trace: Dict[str, Any]) -> list[Dict[str, Any]]:
    trace_id = trace.get("trace_id")
    meta = {
        "trace_id": trace_id,
        "user_id": trace.get("user_id"),
        "started_at": trace.get("started_at"),
        "ended_at": trace.get("ended_at"),
        "status_code": trace.get("status_code"),
        "request": trace.get("request"),
    }

    records: list[Dict[str, Any]] = []

    pairs = [
        ("concept.generate", "concept.generate.input", "concept.generate.output"),
        ("outline.generate", "outline.generate.input", "outline.generate.output"),
        ("chapter.generate", "chapter.generate.input", "chapter.generate.output"),
    ]

    for kind, input_name, output_name in pairs:
        input_event = _find_event(trace, input_name)
        output_event = _find_event(trace, output_name)
        if not input_event or not output_event:
            continue

        records.append(
            {
                "id": f"{trace_id}:{kind}",
                "kind": kind,
                "input": input_event.get("payload", {}),
                "output": output_event.get("payload", {}),
                "meta": meta,
            }
        )

    return records


def main() -> int:
    parser = argparse.ArgumentParser(description="Export request traces into JSONL eval records.")
    parser.add_argument("--trace-dir", default="traces", help="Directory containing trace .json files")
    parser.add_argument("--out", default="eval_traces.jsonl", help="Output JSONL path")
    args = parser.parse_args()

    trace_dir = Path(args.trace_dir)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    count = 0
    with out_path.open("w", encoding="utf-8") as f:
        for trace_path in _iter_trace_files(trace_dir):
            trace = _load_json(trace_path)
            for record in _export_record(trace):
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
                count += 1

    print(f"Wrote {count} records to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

