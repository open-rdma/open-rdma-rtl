#!/usr/bin/env python3
"""Export the complete M1 registered-input benchmark and synchronous reset shell."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile

from export_quartus_rtl import collect_sources, executable_path, validate_sources


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bsc', default='bsc')
    parser.add_argument('--bdir', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    tools = Path(__file__).resolve().parent
    top = 'mkDmaEngineBenchmark'
    sources = collect_sources(executable_path(args.bsc), tools / 'listVlogFiles.tcl',
                              args.bdir.resolve(), args.bdir.resolve(), top)
    by_name = validate_sources(sources)
    text = by_name[f'{top}.v'].read_text()
    ports = re.findall(r'^\s*(input|output)\s+(?:\[(\d+)\s*:\s*(\d+)\]\s*)?(\w+)\s*;', text, re.M)
    if not ports or not {'CLK', 'RST_N', 'payloadPipeOut_first'} <= {p[3] for p in ports}:
        raise RuntimeError('Incomplete benchmark ports')
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and not (output / 'manifest.json').is_file():
        raise RuntimeError(f'Refusing to overwrite unrecognized bundle: {output}')
    with tempfile.TemporaryDirectory(prefix='.m1-rtl-', dir=output.parent) as temporary:
        staging = Path(temporary) / 'bundle'
        rtl = staging / 'rtl'
        rtl.mkdir(parents=True)
        for name, path in by_name.items():
            shutil.copy2(path, rtl / name)
        declarations = [f'    {direction} ' + (f'[{msb}:{lsb}] ' if msb else '') + f'{name};'
                        for direction, msb, lsb, name in ports]
        connections = ',\n'.join(f"        .{name}({'reset_n_q' if name == 'RST_N' else name})"
                                  for _, _, _, name in ports)
        wrapper = ('module m1_core_benchmark(' + ', '.join(p[3] for p in ports) + ');\n'
                   + '\n'.join(declarations) + '\n    (* preserve *) reg reset_n_q;\n'
                   + '    always @(posedge CLK) reset_n_q <= RST_N;\n'
                   + f'    {top} dut(\n{connections}\n    );\nendmodule\n')
        (rtl / 'm1_core_benchmark.v').write_text(wrapper, encoding='ascii')
        names = sorted([*by_name, 'm1_core_benchmark.v'])
        (staging / 'm1.f').write_text(''.join(f'rtl/{name}\n' for name in names), encoding='ascii')
        (staging / 'm1.qip').write_text(''.join(
            f'set_global_assignment -name VERILOG_FILE [file join $::quartus(qip_path) rtl {name}]\n'
            for name in names), encoding='ascii')
        (staging / 'manifest.json').write_text(json.dumps({
            'top': 'm1_core_benchmark', 'bsv_top': top, 'rtl': names,
            'scope': 'core-only, virtual I/O; production payload/done handshake retained',
            'external_port_bits': sum(int(msb) - int(lsb) + 1 if msb else 1
                                      for _, msb, lsb, _ in ports),
        }, indent=2) + '\n', encoding='ascii')
        if output.exists():
            shutil.rmtree(output)
        shutil.move(str(staging), output)
    print(f'Exported complete M1 benchmark to {output}')


if __name__ == '__main__':
    main()
