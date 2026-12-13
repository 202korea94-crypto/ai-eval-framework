"""실행 기록 (검토 모듈 2번 부품) — 프로그램을 실제 데이터로 돌리면서 '지정한 파일의 줄마다 몇 번 실행됐나'를 센다.

왜: 코드를 읽는 검토자는 데이터를 돌려 봐야 보이는 버그를 못 잡았다 (F1). 사람은 다시 돌려 보다가
'이 건너뛰기 줄이 왜 978번이나?' 하고 찾는다 → 그 기록을 검토자에게 같이 보여 준다.
도메인과 무관: 무엇을 어떻게 돌릴지는 벤치마크 쪽 harness 가 정한다.

    python -m factory.review.trace <작업폴더> <대상파일들 JSON> <결과 JSON> <모듈> [인자…]
"""

from __future__ import annotations

import json
import os
import runpy
import sys
import threading
from collections import Counter
from pathlib import Path


def main(argv: list[str]) -> int:
    workdir, targets_json, out_path, module, *args = argv
    workdir = Path(workdir).resolve()
    targets = {str((workdir / t).resolve()): t for t in json.loads(targets_json)}
    counts: Counter = Counter()

    def local(frame, event, arg):
        if event == "line":
            counts[(targets[frame.f_code.co_filename], frame.f_lineno)] += 1
        return local

    def global_trace(frame, event, arg):
        # 대상 파일의 프레임만 줄 단위로 센다 (나머지는 건너뛰어 느려지지 않게)
        return local if frame.f_code.co_filename in targets else None

    os.chdir(workdir)
    sys.path.insert(0, str(workdir))
    sys.argv = [module, *args]
    code = 0
    sys.settrace(global_trace)
    threading.settrace(global_trace)
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    finally:
        sys.settrace(None)
        result = {}
        for (f, line), n in counts.items():
            result.setdefault(f, {})[str(line)] = n
        Path(out_path).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
