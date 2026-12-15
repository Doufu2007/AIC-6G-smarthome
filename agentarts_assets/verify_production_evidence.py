"""Offline evidence check for the six SenseHome production samples (no credentials)."""
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sys


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, label):
    if not ok:
        raise ValueError(label)


def evidence(root):
    def rows(file):
        with (root / file).open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    traces, spans = rows("traces.csv"), rows("final/spans.csv")
    events = [json.loads(x) for x in (root / "events.jsonl").read_text(encoding="utf8").splitlines()]
    cases = [("m1", 2), ("m1inputs", 2)] + [("final", i) for i in range(4)]
    results = []
    for folder, index in cases:
        call = json.loads((root / folder / f"call{index}.json").read_bytes())
        raw = (root / folder / f"raw{index}.txt").read_bytes()
        stream = [json.loads(x[6:]) for x in raw.decode().splitlines() if x.startswith("data: ")]
        names = [x["event"] for x in stream]
        require(call["status"] == 200 and names[-1] == "end" and "error" not in names, "SSE")
        sid = call["session"]
        require(call["case"] == index and re.fullmatch(r"[a-f0-9]{32}", sid), "case")
        trace, = [x for x in traces if x["会话ID"] == sid]
        parts = [x for x in spans if x["会话ID"] == sid]
        require(parts and all(x["请求状态"] == "成功" for x in [trace] + parts), "trace status")
        blocks = []
        if folder == "final":
            end, = [x for x in stream if x["event"] == "workflow_end"]
            require(end["conversation_id"] == sid and "task_end" in names, "conversation")
            expected = ["care-copilot-agent", "inspection-agent", "SenseHome-M1",
                        "SenseHome-Inspection-Care"][index]
            require(end["data"]["workflow_name"] == expected, "route")
            text = end["data"]["answer"]
            blocks = [json.loads(obj) for obj in re.findall(r'```json(.*?)```', text, re.S)]
            answer = blocks[-1] if blocks else json.loads(text)
            if len(blocks) > 1:
                require(index == 1, "unexpected multiple answers")
                for alt in blocks[:-1]:
                    require(alt["read_id"] == answer["read_id"] and alt["actions"] == []
                            and alt["observations"] == answer["check"]["observations"],
                            "inconsistent corrections")
        else:
            end, = [x["data"] for x in stream if x["event"] == "workflow_finished"]
            require(end["status"]["desc"] == "succeeded", "workflow status")
            answer = json.loads(end["outputs"]["responseContent"])
        require(answer.get("actions", answer.get("checklist", {}).get("actions")) == [], "actions")
        rid = answer.get("read_id")
        if index in (0, 3):
            care = answer if index == 0 else answer["care"]
            require(care["agent_role"] == "care-copilot-agent" and care["actions"] == []
                    and "SOP-002" in care["rule_refs"], "care")
        if index == 2:
            require(answer["agent_role"] == "leave-home-agent", "leave role")
        if index == 1:
            require(answer["agent_role"] == "inspection-agent", "inspection role")
        if index == 3:
            require(answer["agent_role"] == "inspection-care" and answer["inspection"]["actions"] == [],
                    "combined report")
            outputs = [x["输出"] for x in parts]
            require(rid and any(rid in x and "SOP-002" not in x for x in outputs)
                    and any(rid not in x and "SOP-002" in x for x in outputs)
                    and any(rid in x and "SOP-002" in x for x in outputs), "branch evidence")
        if index:
            require(isinstance(rid, str) and re.fullmatch(r"[a-f0-9]{10}", rid), "read ID")
            event, = [x for x in events if rid and x.get("read_id") == rid]
            require(event["method"] == "tools/call" and event["writes"] == 0
                    and event["tool"] == "sensehome_get_device_state"
                    and event["error"] is False, "MCP")
            start = datetime.fromisoformat(call["at"]).replace(tzinfo=timezone(timedelta(hours=8)))
            elapsed = (datetime.fromisoformat(event["at"]) - start).total_seconds()
            require(0 <= elapsed <= call["seconds"] + 0.01, "MCP outside request window")
            inspect = answer["inspection"] if index == 3 else answer
            require(inspect["read_id"] == rid and any(rid in x["输出"] for x in parts), "read_id")
            table = inspect.get("checklist") or inspect["check"]
            state = dict(event["states"])
            seen = {x["entity_id"]: x["state"] for x in table["observations"]}
            for key in ("binary_sensor.front_door", "sensor.living_temperature"):
                require(seen[key] == state[key], "observation")
            if index == 2:
                require("light.living" in {x["entity_id"] for x in table["preserved"]}, "preserve")
        else:
            require(not rid, "unexpected read")
        results.append(dict(sample=f"{folder}/{index}", http=call["status"], seconds=call["seconds"],
                            trace_start=trace["开始时间"], tokens=int(trace["Total Token"].replace(",", "")),
                            spans=len(parts), read_id=rid, fenced_blocks=len(blocks), session_sha256=digest(sid.encode()),
                            trace_sha256=digest(trace["Trace ID"].encode()), sse_sha256=digest(raw)))
    for key in ("session_sha256", "trace_sha256"):
        require(len({x[key] for x in results}) == len(results), "duplicate")
    require(len({x["read_id"] for x in results if x["read_id"]}) == 5, "duplicate read ID")
    return results


if __name__ == "__main__":
    print(json.dumps(evidence(Path(sys.argv[1])), indent=2))
