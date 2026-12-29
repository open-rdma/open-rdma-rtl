"""Reconstruct requests, DMA service, commits and frames from saved port edges."""
import argparse
from collections import defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
import csv
import gzip
import hashlib
import json
from pathlib import Path
from statistics import mean

from m0_chain_model import TxDmaReadRequest
from model_wqe import dma_chunks, pack_wqe, semantic_request
from openrdma_flow_tb.sim.runner import validate_results
from openrdma_flow_tb.tx.model.dma_phasea import (DmaMessageDone, DmaReadRequest,
                                                  completion_beats)
from openrdma_flow_tb.tx.model.m2 import MessageContext, packetize, WIRE_LEGACY_PRIVATE
from openrdma_flow_tb.tx.model.m3 import (EthPacket, TxCommit, TxEgressEvent,
                                         expected_frame, frame_word_bytes)
from run import PATHS, plan, save, sha
from workload import MAC, preparation, token, workload


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def load(path):
    edges = defaultdict(list)
    last = -1
    with gzip.open(path, 'rt') as stream:
        for line in stream:
            t, port, word = line.split()
            t = int(t)
            assert t >= 0 and t >= last and (not edges[port] or t > edges[port][-1][0]), line
            edges[port].append((t, int(word, 16)))
            last = t
    return edges


def submissions(edges, cfg, specs, case):
    compact = case['path'] == 'B2'
    accepted = edges.pop('submissionPipeIn' if compact else 'wqeAddressIn')
    reads, replies = edges.pop('wqeReadReqOut', []), edges.pop('wqeReadRespIn', [])
    assert len(accepted) == len(specs)
    assert len(reads) == len(replies) == (0 if compact else 16 * len(specs))
    prep = preparation(case)
    for i, (t, value) in enumerate(accepted):
        assert t >= (accepted[i-1][0] + 1 if i else 0) + prep
        if case['mode'] == 'matched39':
            assert t == i * 39, ('offered schedule not accepted', i, t)
        if compact:
            assert value == token(specs[i])
            continue
        assert value == cfg.wqe_base + 128 * i
        raw = pack_wqe(specs[i])
        for j in range(16):
            rt, addr = reads[i * 16 + j]
            st, data = replies[i * 16 + j]
            assert rt > t and st > rt and addr == value + j * 8
            assert data == (j << 64) | int.from_bytes(raw[8*j:8*j+8], 'little')
    return [t for t, _ in accepted], [t for t, _ in replies[15::16]]


def check_dma(edges, cfg, specs, chunks, bells, fetched):
    probes = edges.pop('probeRequestPipeOut')
    dma = edges.pop('dmaReadReqPipeOut')
    assert len(probes) == len(dma) == len(chunks)
    first, request = {}, {}
    for c, (pt, probe), (t, raw) in zip(chunks, probes, dma):
        i = c['request_id']
        s = specs[i]
        assert bells[i] < pt <= t and (not fetched or fetched[i] < pt)
        expected = TxDmaReadRequest(i, s.qpn, s.slot_id, s.debug_seq, s.pmtu,
            s.start_psn, s.psn_count, s.payload_length, 0, c['dma_seq'], c['physical_addr'],
            c['remote_addr'], c['length'], s.remote_key, c['is_first'], c['is_last'])
        assert probe == expected.pack(), ('request', i, c['dma_seq'])
        actual = DmaReadRequest.unpack(raw)
        assert raw == DmaReadRequest(int(actual.tag), i, c['dma_seq'], c['physical_addr'],
            c['length'], c['message_offset'], c['is_first'], c['is_last']).pack(), ('dma', i)
        if c['is_first']:
            request[i], first[i] = pt, t

    pending = {}
    completed = {}
    high = 0
    # Admission uses the outstanding count before same-edge retirement.
    events = [(t, 0, value) for t, value in dma]
    events += [(t, 1, value) for t, value in edges.pop('dmaCompletionPipeIn')]
    for t, response, value in sorted(events):
        if not response:
            req = DmaReadRequest.unpack(value)
            tag = int(req.tag)
            assert tag not in pending and len(pending) < cfg.dma_outstanding
            pending[tag] = (t + max(1, cfg.dma_latency), int(req.wqeTag),
                            deque(b.pack() for b in completion_beats(req)))
            high = max(high, len(pending))
        else:
            assert cfg.stall == 'none' or t % cfg.stall_period
            ready = [tag for tag, (due, _, _) in pending.items() if due <= t]
            assert ready
            tag = ready[-1] if cfg.completion_order == 'reverse_batch' else ready[0]
            _, msg, beats = pending[tag]
            assert beats.popleft() == value, ('completion', msg, t)
            if not beats:
                completed[msg] = t
                del pending[tag]
    assert not pending and len(completed) == len(specs)
    done = edges.pop('dmaMessageDonePipeOut')
    assert len(done) == len(specs)
    for i, (t, raw) in enumerate(done):
        assert t >= completed[i] and raw == DmaMessageDone(i, cfg.payload_size,
            (cfg.payload_size + 1023) // 1024).pack(), ('done', i)
    return request, first, completed, high


def check_frames(edges, specs, first_dma, completed):
    # Commits are ordered, physical channels can finish out of order. Match by
    # channel and packet identity; the final packet index need not finish last.
    words = [deque(edges.pop(f'channel{i}PipeOut', [])) for i in range(4)]
    commits = deque(edges.pop('txCommitPipeOut'))
    egress = {}
    for t, raw in edges.pop('txEgressPipeOut'):
        event = TxEgressEvent.unpack(raw)
        key = (int(event.requestId), int(event.packetIndex))
        assert key not in egress
        egress[key] = (t, event)
    sof, eof, first_eof = {}, {}, {}
    wire = hashlib.sha256()
    for i, s in enumerate(specs):
        ctx = MessageContext(i, s.qpn, s.qpn, s.slot_id, s.debug_seq, s.pmtu, s.start_psn,
                             s.psn_count, s.remote_addr, s.remote_key, s.payload_length,
                             WIRE_LEGACY_PRIVATE, 0, 0, 0)
        for j, pkt in enumerate(packetize(ctx, s.payload())):
            frame = expected_frame(pkt.descriptor, pkt.payload, MAC)
            ct, raw = commits.popleft()
            ch = int(TxCommit.unpack(raw).channel)
            assert raw == TxCommit(i, s.qpn, frame.psn, j, ch, frame.traffic_class).pack()
            assert first_dma[i] < ct
            data = bytearray()
            while True:
                t, value = words[ch].popleft()
                beat = EthPacket.unpack(value)
                assert t >= ct and int(beat.sof) == int(not data)
                assert (int(beat.requestId), int(beat.qpn), int(beat.destQpn), int(beat.psn),
                        int(beat.isFirst), int(beat.isLast), int(beat.trafficClass)) == (
                        i, s.qpn, s.qpn, frame.psn, frame.is_first, frame.is_last, frame.traffic_class)
                if not data and not j:
                    sof[i] = t
                data.extend(frame_word_bytes(beat))
                if int(beat.eof):
                    break
            assert data == frame.data, ('frame', i, j)
            wire.update(data)
            et, event = egress.pop((i, j))
            assert et >= t and (int(event.channel), int(event.psn), int(event.qpn)) == (ch, frame.psn, s.qpn)
            if not j:
                first_eof[i] = t
            eof[i] = max(eof.get(i, 0), t)
        assert eof[i] > completed[i]
    assert not commits and not egress and not any(words) and not edges
    return sof, first_eof, eof, wire.hexdigest()


def analyze(case, edges):
    cfg, specs = workload(case)
    chunks = [c for s in specs for c in dma_chunks(s)]
    hashes = [digest(list(map(semantic_request, specs))), digest(chunks)]
    if 'original_hashes' in case:
        assert hashes == list(case['original_hashes'])
    reads = edges.get('wqeReadReqOut', [])
    spans = [reads[i+15][0] - reads[i][0] for i in range(0, len(reads), 16)]
    bells, fetched = submissions(edges, cfg, specs, case)
    req, dma, completed, high = check_dma(edges, cfg, specs, chunks, bells, fetched)
    sof, first_eof, eof, wire_hash = check_frames(edges, specs, dma, completed)
    n = len(specs)
    prep = preparation(case)
    compact = case['path'] == 'B2'
    starts = ([39*i for i in range(n)] if case['mode'] == 'matched39'
              else [0] + [t+1 for t in bells[:-1]])
    points = [dict(msg=i, producer_start=starts[i],
                   eligible=starts[i]+prep, accepted=bells[i],
                   request_probe=req[i], dma=dma[i], sof=sof[i], packet0_eof=first_eof[i],
                   last_eof=eof[i]) for i in range(n)]
    row = dict(path=case['path'], mode=case['mode'], messages=n, payload=cfg.payload_size,
        qps=cfg.qps, latency=cfg.dma_latency, outstanding=cfg.dma_outstanding,
        order=cfg.completion_order, stall=cfg.stall, producer_prep_cycles=prep,
        modeled_store_bytes=8 if compact else 144, fetch_words_per_msg=len(reads)/n,
        mean_fetch_first_to_last=mean(spans) if spans else 0,
        dma_chunks=len(chunks), dma_high_water=high, request_sha256=hashes[0],
        chunks_sha256=hashes[1], frame_sha256=wire_hash)
    for end in ('request_probe', 'dma', 'sof', 'packet0_eof', 'last_eof'):
        row['cold_' + end] = points[0][end] - bells[0]
        row['mean_' + end] = mean(p[end] - p['accepted'] for p in points)
    row['mean_producer_to_eof'] = mean(p['last_eof'] - p['producer_start'] for p in points)
    row['mean_admission_wait'] = mean(p['accepted'] - p['eligible'] for p in points)
    row['full_bits_cycle'] = n * cfg.payload_size * 8 / (max(eof.values()) - bells[0])
    # Middle half by completion rank. Count all messages in (lo, hi], including ties.
    times = sorted(eof.values())
    lo, hi = times[n//4-1], times[3*n//4-1]
    count = sum(lo < t <= hi for t in times)
    row.update(window_start=lo, window_end=hi, window_count=count,
               steady_bits_cycle=count * cfg.payload_size * 8 / (hi-lo),
               steady_msg_cycle=count / (hi-lo),
               steady_ii=(bells[3*n//4-1]-bells[n//4-1]) / (3*n//4-n//4))
    return row, points


def verify(job):
    dest, group, case, raw_hash = job
    try:
        assert json.loads((dest / 'case.json').read_text()) == case
        validate_results(dest / 'results.xml', 'long')
        assert sha(dest / 'edges.tsv.gz') == raw_hash
        row, points = analyze(case, load(dest / 'edges.tsv.gz'))
        return dict(group=group, **row), points
    except Exception as exc:
        raise RuntimeError(dest.name) from exc


def write_csv(path, rows):
    with path.open('x') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('--jobs', type=int, default=6)
    parser.add_argument('--save', type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError('Python assertions are required')
    root = args.root.resolve()
    manifest = json.loads((root / 'manifest.json').read_text())
    for path, h in manifest['source'].items():
        assert sha(root / 'source' / path) == h, path
    sims = json.loads((root / 'simulation.json').read_text())
    assert manifest['groups'] and manifest['clock_ps'] == 2000
    assert not sims['failures'] and sims['attempted'] == 3 * len(manifest['groups'])
    expected = json.loads(json.dumps(dict(plan())))
    jobs = []
    for name, group in manifest['groups'].items():
        assert expected[name] == group
        for path in PATHS:
            dest = root / f'{name}-{path}'
            jobs.append((dest, name, dict(group, path=path), sims['edges'][dest.name]))
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(verify, jobs))
    profile = manifest.get('profile', 'original')
    for row, _ in results:
        row['profile'] = profile
    for i in range(0, len(results), 3):
        triplet = results[i:i+3]
        for key in ('request_sha256', 'chunks_sha256', 'frame_sha256'):
            assert len({row[key] for row, _ in triplet}) == 1, key
        assert triplet[0][1] == triplet[1][1], 'identically paced V0 paths differ'
    if args.save:
        args.save.mkdir(parents=True, exist_ok=False)
        for (dest, *_), (_, points) in zip(jobs, results):
            write_csv(args.save / (dest.name + '.csv'), points)
        write_csv(args.save / 'comparison.csv', [row for row, _ in results])
        code = [Path(__file__), Path(__file__).with_name('run.py'), Path(__file__).with_name('workload.py')]
        for p in code:
            (args.save / p.name).write_bytes(p.read_bytes())
        save(args.save / 'validation.json', dict(status='PASS', cases=len(results), profile=profile,
             manifest_sha256=sha(root / 'manifest.json'), simulation_sha256=sha(root / 'simulation.json'),
             checker_sha256=sha(Path(__file__)), files={p.name:sha(p) for p in args.save.iterdir()}))
    print(f'{len(results)} cases, {len(results)//3} paired groups PASS')


if __name__ == '__main__':
    main()
