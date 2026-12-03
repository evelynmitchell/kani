#!/usr/bin/env python3
# Copyright Kani Contributors
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Check that kani-driver's memory does not grow with the traces of reach checks.

With the default assertion reachability checks, CBMC returns a full JSON trace
for each reachable check. On `reach_check_trace_memory.rs` those traces come to
about 560 MB, and kani-driver, which holds and parses all of CBMC's output,
peaked at 1.9 GB where CBMC itself needed 0.27 GB. With
`--no-assertion-reach-checks` the driver needs a few MB.

The driver's peak is read from its own high-water mark (`VmHWM`), sampled while
it runs. A sample can only be at or below the true peak, so the check cannot
fail on a driver that stayed within the bound. The samples come from `/proc`, so
the bound is checked on Linux only; elsewhere the harness still runs, and the
`expected` file holds only the lines that hold on every platform.
"""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
HARNESS = HERE / 'reach_check_trace_memory.rs'
# The driver needs a few MB with the reach checks off. The bound leaves room
# for ordinary growth, and is well below the 1.9 GB this test was written for.
BOUND_MB = 512


def high_water_mb(pid):
    """The process's peak resident memory so far, in MB, or None once it's gone."""
    try:
        with open(f'/proc/{pid}/status') as status:
            for line in status:
                if line.startswith('VmHWM:'):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return None


def children(pid):
    """The process's children, from every thread: the driver starts CBMC from a worker thread."""
    kids = []
    try:
        threads = os.listdir(f'/proc/{pid}/task')
    except OSError:
        return kids
    for thread in threads:
        try:
            with open(f'/proc/{pid}/task/{thread}/children') as listed:
                kids.extend(int(kid) for kid in listed.read().split())
        except OSError:
            pass
    return kids


def name(pid):
    try:
        with open(f'/proc/{pid}/comm') as comm:
            return comm.read().strip()
    except OSError:
        return None


def run(label, extra_args):
    """Run Kani on the harness; return its output and the peaks of kani-driver and CBMC."""
    with tempfile.TemporaryDirectory() as workdir:
        # `kani` is kani-driver itself (the launcher execs it), so its pid is the driver's.
        kani = subprocess.Popen(
            ['kani', str(HARNESS), *extra_args],
            cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        driver_mb = cbmc_mb = 0
        while kani.poll() is None:
            driver_mb = max(driver_mb, high_water_mb(kani.pid) or 0)
            for kid in children(kani.pid):
                if name(kid) == 'cbmc':
                    cbmc_mb = max(cbmc_mb, high_water_mb(kid) or 0)
            time.sleep(0.1)
        output = kani.stdout.read()
    print(f'{label}: kani-driver peak at least {driver_mb} MB, CBMC peak at least {cbmc_mb} MB',
          file=sys.stderr)
    return output, driver_mb


def main():
    measure = sys.platform.startswith('linux')
    if not measure:
        print('No /proc on this platform: the memory bound is not checked.', file=sys.stderr)
    failed = False
    for label, args in [('reach checks on', []),
                        ('reach checks off', ['--no-assertion-reach-checks'])]:
        output, driver_mb = run(label, args)
        if 'VERIFICATION:- SUCCESSFUL' in output:
            print(f'{label}: VERIFICATION:- SUCCESSFUL')
        else:
            print(f'{label}: verification did not succeed\n{output}')
            failed = True
        if not measure:
            continue
        if driver_mb == 0:
            print(f'{label}: kani-driver\'s memory was never sampled')
            failed = True
        elif driver_mb <= BOUND_MB:
            print(f'{label}: kani-driver stayed within its bound')
        else:
            print(f'{label}: kani-driver reached {driver_mb} MB, over its bound of {BOUND_MB} MB')
            failed = True
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
