#!/usr/bin/env python3
"""运行 10 道评测题：记录召回块、答案、关键事实命中与证据覆盖。

输出 eval/results_raw.json（逐题完整记录），供人工复核后形成 eval/results.json / report.md。

用法：
    python -I scripts/evaluate.py [--no-llm] [--ids Q1,Q2]
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from engine import qa  # noqa: E402
from engine.retriever import Retriever  # noqa: E402


def norm(s):
    s = (s or "").lower()
    s = re.sub(r"[\s,，]", "", s)
    return s


def check_facts(answer, key_facts):
    ans = norm(answer)
    groups = []
    for group in key_facts:
        matched = [tok for tok in group if norm(tok) in ans]
        groups.append({"accepted": group, "matched": matched, "ok": bool(matched)})
    return groups


def check_evidence(sources, evidence):
    out = []
    for ev in evidence:
        hits = []
        for i, s in enumerate(sources, 1):
            if s["company"] != ev["company"]:
                continue
            content = norm(s["content"])
            matched_kw = [kw for kw in ev["keywords"] if norm(kw) in content]
            if matched_kw:
                hits.append({"ref": i, "page": s["page"], "keywords": matched_kw, "chunk_id": s["chunk_id"]})
        out.append({
            "company": ev["company"],
            "gold_page": ev.get("page"),
            "keywords": ev["keywords"],
            "ok": bool(hits),
            "hits": hits,
        })
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--ids", default="")
    args = parser.parse_args()

    questions = json.loads((config.EVAL_DIR / "questions.json").read_text(encoding="utf-8"))
    if args.ids:
        wanted = set(args.ids.split(","))
        questions = [q for q in questions if q["id"] in wanted]

    retriever = Retriever(str(config.INDEX_DIR), str(config.DATA_DIR / "models"))
    results = []
    out_path = config.EVAL_DIR / "results_raw.json"
    for q in questions:
        print(f"\n=== {q['id']} [{q['type']}] {q['question']}")
        t = time.time()
        res = qa.ask(retriever, q["question"], use_llm=not args.no_llm)
        elapsed = round(time.time() - t, 2)
        facts = check_facts(res["answer"], q["key_facts"])
        evidence = check_evidence(res["sources"], q["evidence"])
        n_fact_ok = sum(1 for f in facts if f["ok"])
        n_ev_ok = sum(1 for e in evidence if e["ok"])
        record = {
            "id": q["id"],
            "type": q["type"],
            "panorama": q["panorama"],
            "company": q["company"],
            "question": q["question"],
            "gold_answer": q["gold_answer"],
            "answer": res["answer"],
            "llm_error": res["llm_error"],
            "debug": res["debug"],
            "elapsed": res["elapsed"],
            "elapsed_wall": elapsed,
            "fact_checks": facts,
            "fact_coverage": f"{n_fact_ok}/{len(facts)}",
            "evidence_checks": evidence,
            "evidence_coverage": f"{n_ev_ok}/{len(evidence)}",
            "retrieved": [
                {
                    "ref": s["ref"],
                    "chunk_id": s["chunk_id"],
                    "company": s["company"],
                    "code": s["code"],
                    "chapter": s["chapter"],
                    "section": s["section"],
                    "page": s["page"],
                    "type": s["type"],
                    "scores": s["scores"],
                    "content": s["content"],
                }
                for s in res["sources"]
            ],
        }
        results.append(record)
        print(f"fact {record['fact_coverage']}  evidence {record['evidence_coverage']}  "
              f"sources {len(record['retrieved'])}  {elapsed}s  llm_error={res['llm_error']}")
        print("answer:", res["answer"][:260].replace("\n", " "))

    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n写入 {out_path}")


if __name__ == "__main__":
    main()
