"""Create fixed input fixtures; this script does not invoke any model."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
traces = ROOT / "output" / "demo-traces"
traces.mkdir(parents=True, exist_ok=True)
for case in json.loads((ROOT / "examples" / "cases.json").read_text()):
    answer = json.loads(case["expected_answer"])
    prompt = case["question"]
    trace = {
        "trace_id": case["id"], "app_name": "synthetic-content-demo",
        "question": prompt, "system_prompt": "",
        "final_answer": json.dumps({"decision": answer["expected_decision"], "reason": json.loads(prompt)["scenario"]}),
    }
    (traces / f'{case["id"]}.json').write_text(json.dumps(trace, indent=2) + "\n")
