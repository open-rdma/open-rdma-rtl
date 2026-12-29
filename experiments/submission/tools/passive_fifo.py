"""Simulation-only passive sampling of fresh BSC Verilog; no DUT state writes."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[3]
EXP = ROOT / 'experiments/submission'
BSC = '/home/ziheng/.local/opt/bsc-2025.01.1/bin/bsc'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sampler(label, header, expressions):
    # Pre-edge values: FIFO occupancy at this edge describes the previous
    # transition, and ENQ/DEQ at this edge describes the next transition.
    fmt = ','.join(['%0d'] * len(expressions))
    return ('\n// BEGIN E1 PASSIVE SAMPLER (simulation only)\n'
            'integer e1_fd; reg [8191:0] e1_prefix;\n'
            'initial begin\n  e1_fd = 0;\n'
            '  if ($value$plusargs("E1_PASSIVE=%s", e1_prefix)) begin\n'
            f'    e1_fd = $fopen({{e1_prefix, ".{label}.csv"}}, "w");\n'
            '    if (e1_fd == 0) $fatal(1, "E1 sampler cannot open trace");\n'
            f'    $fdisplay(e1_fd, "{header}");\n  end\nend\n'
            'always @(posedge CLK) if (e1_fd != 0) begin\n'
            f'  $fdisplay(e1_fd, "{fmt}", {", ".join(expressions)});\n'
            'end\nfinal if (e1_fd != 0) $fclose(e1_fd);\n'
            '// END E1 PASSIVE SAMPLER\n')


def inject(text, label, fields):
    if text.count('endmodule') != 1:
        raise ValueError('Expected exactly one module')
    for _, expr in fields:
        # All sampling expressions must refer to existing generated identifiers.
        if expr not in {'$time'} and not all(token in text for token in re.findall(r'[A-Za-z_][A-Za-z_0-9$]*', expr)):
            raise ValueError(f'Missing generated expression: {expr}')
    block = sampler(label, ','.join(k for k, _ in fields), [v for _, v in fields])
    sampled = text.replace('endmodule', block + 'endmodule')
    if sampled.replace(block, '') != text:
        raise AssertionError('Sampler transformation modified DUT bytes')
    return sampled


OTHER_EXPERIMENTS = ('experiments/reliability/', 'experiments/implementation/',
                     'experiments/formal/', 'experiments/lifecycle/')


def scoped_changes(before, after, *, bsv_only=False):
    changes = {name:{'before':before['files'].get(name),'after':after['files'].get(name)}
               for name in set(before['files'])|set(after['files'])
               if before['files'].get(name)!=after['files'].get(name)}
    relevant = {name:entry for name,entry in changes.items()
                if not name.startswith(OTHER_EXPERIMENTS) and (not bsv_only or name.endswith('.bsv'))}
    if relevant:
        raise RuntimeError(f'Dependency source freeze violated: {json.dumps(relevant,sort_keys=True)}')
    return changes


def bsv_hash(state):
    files = {name:digest for name,digest in state['files'].items()
             if name.endswith('.bsv') and not name.startswith(OTHER_EXPERIMENTS)}
    return hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()


def prepare(out: Path):
    if out.exists():
        raise FileExistsError(f'Refusing existing build evidence: {out}')
    out.mkdir(parents=True)
    import sys
    sys.path.insert(0, str(ROOT/'shared/python'))
    from openrdma_flow_tb.provenance import source_state
    source_before = source_state(ROOT)
    (out/'source-manifest.json').write_text(json.dumps(source_before,indent=2)+'\n')
    pristine = out / 'pristine-verilog'
    pristine.mkdir()
    paths = [EXP/'tb', ROOT/'integrations/tx/src']
    paths += [ROOT/f'{m}/src' for m in ('m0_doorbell_analysis', 'm1_dma_engine', 'm2_packet_assembly', 'm3_mrc_tx_scheduler')]
    paths += [ROOT/'shared/bsv/common', ROOT/'shared/bsv/tx']
    cmd = [BSC, '-u', '-check-assert', '-verilog', '-p', ':'.join(map(str, paths))+':+',
           '-bdir', str(pristine), '-vdir', str(pristine), '-info-dir', str(pristine),
           '-g', 'mkE1M0DoorbellChain', str(EXP/'tb/E1M0DoorbellChain.bsv')]
    with (out/'bsc.log').open('w') as log:
        subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
    instrumented = out/'sampled-verilog'
    instrumented.mkdir()
    specs = {}
    base = [('time_ns', '$time'), ('resetn', 'RST_N')]
    # Actual production FIFOs: these have both ENQ and DEQ at the same instance.
    specs['mkDmaCompletionReorder.v'] = base + [(f'{q}_{s.lower()}', f'{q}${s}')
        for q in ('dmaReqQ', 'issueOrderQ') for s in ('ENQ','DEQ','CLR','EMPTY_N','FULL_N')]
    specs['mkDmaCompletionReorder.v'] += [(f'ctx{i}', f'ctxValid_{i}') for i in range(8)]
    specs['mkContextChunkSynchronizer.v'] = base + [
        ('active_mask','activeMask'),('in_message','inMessage'),
        ('chunk_first','chunkQ$D_OUT[1]'),('release','releaseQ$DEQ')]
    specs['mkContextChunkSynchronizer.v'] += [(f'{q}_{s.lower()}',f'{q}${s}')
        for q in ('contextQ','chunkQ') for s in ('ENQ','DEQ','CLR','EMPTY_N','FULL_N')]
    specs['mkDmaChunkNormalizer.v'] = base + [
        ('active_mask','activeMask'),('in_message','inMessage'),
        ('chunk_first','chunkQ$D_OUT[1]'),('release','retireQ$DEQ')]
    specs['mkDmaChunkNormalizer.v'] += [(f'{q}_{s.lower()}',f'{q}${s}')
        for q in ('chunkQ','burstQ') for s in ('ENQ','DEQ','CLR','EMPTY_N','FULL_N')]
    specs['mkOrderedDmaReadScheduler.v'] = base + [
        ('free_mask','freeMask'), ('burst_pending','burstQ$EMPTY_N'),
        ('scheduled_not_full','scheduledQ$FULL_N'), ('allocate','WILL_FIRE_RL_allocateBurst'),
        ('retire','EN_retireIn_enq')]
    top = (pristine/'mkE1M0DoorbellChain.v').read_text()
    specs['mkE1M0DoorbellChain.v'] = base + [(name, name) for name in (
        'EN_submissionPipeIn_enq', 'RDY_submissionPipeIn_enq',
        'EN_dmaReadReqPipeOut_deq', 'RDY_dmaReadReqPipeOut_deq',
        'EN_dmaCompletionPipeIn_enq', 'RDY_dmaCompletionPipeIn_enq')]
    # M3's mkMrcFIFOF has an explicit registered occupied count and push/pop
    # pulses. Observe source state directly, never infer depth from ready alone.
    m3 = (pristine/'mkDmaPhaseAIntegration.v').read_text()
    fifos = ['scheduler_firstDescQ_fifo', 'scheduler_commitQ_fifo']
    fifos += [f'scheduler_encoder{i}_{q}_fifo' for i in range(4) for q in ('frameQ','packetQ')]
    specs['mkDmaPhaseAIntegration.v'] = list(base)
    for q in fifos:
        specs['mkDmaPhaseAIntegration.v'].append((f'{q}_occupied', f'{q}_occupied'))
        for action, slot in (('pushed','writeSlot'), ('popped','readSlot')):
            expr = f'{q}_{action}$whas' if q == 'scheduler_commitQ_fifo' else f'{q}_{slot}$EN'
            specs['mkDmaPhaseAIntegration.v'].append((f'{q}_{action}', expr))
    file_maps = {}
    for path in sorted(pristine.glob('*.v')):
        text = path.read_text()
        new = inject(text, path.stem, specs[path.name]) if path.name in specs else text
        dest = instrumented/path.name
        dest.write_text(new)
        file_maps[path.name] = {'pristine_sha256':sha(path), 'sampled_sha256':sha(dest),
                               'sampler_only_transform':True, 'sampled':path.name in specs}
    source_after = source_state(ROOT)
    changes = scoped_changes(source_before, source_after)
    (out/'source-manifest-after.json').write_text(json.dumps(source_after,indent=2)+'\n')
    manifest = {'bsc_command':cmd, 'files':file_maps, 'samplers':specs,
                'active_source_sha256':source_before['source_sha256'],
                'active_source_sha256_after':source_after['source_sha256'],
                'bsv_dependencies_sha256':bsv_hash(source_before),
                'other_experiment_changes':changes,
                'dependency_source_unchanged_during_build':True,
                'scope':'Fresh BSC build; only appended read-only $fdisplay blocks in simulation Verilog copies.',
                'production_bsv_modified':False}
    (out/'build-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    return manifest


if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('--out',type=Path,required=True)
    args = p.parse_args(); prepare(args.out.resolve())
