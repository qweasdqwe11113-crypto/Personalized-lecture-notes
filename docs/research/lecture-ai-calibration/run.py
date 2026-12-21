"""Run two blinded passes through the production lecture evaluator on synthetic fixtures."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import time
from urllib.parse import urlsplit

from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'server'))

from lecture import ai_evaluation  # noqa: E402
from llm.qwen import ModelError, call_qwen  # noqa: E402


def iso_now():
    return datetime.now(timezone.utc).isoformat()


def evaluate(case, repeat, model):
    lecture = case['lecture']
    prepared = ai_evaluation.prepare(lecture, model)
    row = dict(case_id=case['id'], repeat=repeat, requested_model=model, rubric=prepared.prompt_version,
               input_sha256=prepared.sha256, started_at=iso_now())
    start = time.monotonic()
    try:
        response = call_qwen(prepared, lambda: None)
        row.update(response_model=response.metadata.get('response_model'), usage=response.usage,
                   raw_response=response.content)
        row.update(status='ok', report=ai_evaluation.report_from_output(response.content, lecture))
    except ModelError as exc:
        row.update(status='failed', error_code=exc.code)
    return dict(row, elapsed_seconds=round(time.monotonic() - start, 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New JSONL file. Existing results are never overwritten.')
    args = parser.parse_args()
    fixture = (HERE / 'cases.json').read_bytes()
    cases = json.loads(fixture)
    load_dotenv(ROOT / '.env')
    endpoint = urlsplit(os.environ.get('QWEN_BASE_URL', ''))
    if endpoint.scheme not in ('http', 'https') or not endpoint.hostname:
        parser.error('Configure the existing project language model first.')
    model = os.environ.get('QWEN_MODEL', 'qwen3.8-27b')
    header = dict(type='manifest', timestamp=iso_now(), requested_model=model, rubric=ai_evaluation.VERSION,
                  code_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                  cases_sha256=hashlib.sha256(fixture).hexdigest(),
                  protocol_sha256=hashlib.sha256((HERE / 'protocol.md').read_bytes()).hexdigest(),
                  order_seeds=[2026122201, 2026122202], requests=len(cases) * 2)
    with args.output.open('x', encoding='utf-8') as log, ThreadPoolExecutor(max_workers=3) as pool:
        log.write(json.dumps(header, ensure_ascii=False) + '\n')
        log.flush()
        for repeat, seed in enumerate(header['order_seeds'], 1):
            ordered = cases.copy()
            random.Random(seed).shuffle(ordered)
            pending = [pool.submit(evaluate, case, repeat, model) for case in ordered]
            for task in as_completed(pending):
                row = task.result()
                log.write(json.dumps(row, ensure_ascii=False) + '\n')
                log.flush()
                print(f"{row['case_id']} pass {repeat}: {row['status']}", flush=True)


if __name__ == '__main__':
    main()
