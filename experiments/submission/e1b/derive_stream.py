"""Sensitivity control only: eliminate V0 word-path FIFO scheduling conflicts."""
from pathlib import Path
import sys

source = Path(sys.argv[1]).read_text()
# FIFO enq/first/deq remain guarded. Explicit notFull queries create conflicts
# with the opposite port; captureRead consumes this queue, it does not write it.
for before, after in (
    ('issueRead(active && !issueComplete && readReqQ.notFull)',
     'issueRead(active && !issueComplete)'),
    ('captureRead(active && readRespQ.notFull)', 'captureRead(active)'),
    ('acceptReadResponse(readRespQ.notFull)', 'acceptReadResponse'),
):
    if source.count(before) != 1:
        raise ValueError(f'V0 source changed: {before}')
    source = source.replace(before, after)
Path(sys.argv[2]).write_text(source)
