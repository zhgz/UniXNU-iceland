#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compile Ath12kWifi with OPD2513 WCN7860 (Peach, 17cb:110e) patches applied."""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BOARD = Path(__file__).resolve().parents[1]
PATCH_DIR = BOARD / 'package/wifi/ath12k-peach'

KEEP = {
    '_nw_wifi_start', '_nw_wifi_step', '_nw_wifi_stop', '_nw_wifi_stats', '_nw_wifi_set_events', '_nw_wifi_scan',
    '_nw_wifi_scan_frequencies', '_nw_wifi_bss_count', '_nw_wifi_bss_get', '_nw_wifi_connect', '_nw_wifi_disconnect',
    '_nw_wifi_teardown_pending', '_nw_wifi_tx', '_nw_wifi_status_get', '_nw_wifi_where', '_nw_wifi_power',
    '_nw_wifi_tx_packet', '_nw_wifi_tx_packet_ex', '_nw_wifi_tx_queue_configure', '_nw_wifi_tx_queue_stats_get',
    '_nw_wifi_link_state', '_nw_wifi_diag_summary', '_nw_wifi_country_get',
    '_nw_wifi_tx_reasons', '_nw_wifi_buffer_stats_get', '_nw_wifi_buffer_pool_configure', '_nw_wifi_buffer_pool_trim',
    '_nw_wifi_irq_mode', '_nw_wifi_irq_pending', '_nw_wifi_wait_ms', '_nw_wifi_poll',
    '_nw_wifi_m3_request', '_nw_wifi_m3_state',
    '_nw_wifi_control_transport_set', '_nw_wifi_control_attach', '_nw_wifi_control_detach',
    '_nw_wifi_control_receive', '_nw_wifi_control_writable', '_nw_wifi_control_stats_get',
    '_nw_wifi_awdl_set_events', '_nw_wifi_awdl_configure', '_nw_wifi_awdl_tx',
    '_nw_wifi_awdl_status_get', '_nw_wifi_awdl_set_chanseq', '_nw_wifi_awdl_sleep_quiesce',
    '_nw_wifi_awdl_tx_action', '_nw_wifi_awdl_set_service_tlvs', '_nw_awdl_diag_rxcfg',
    '_nw_wifi_set_platform',
}


def find_llvm_tool(name: str) -> Path:
    hit = shutil.which(name)
    if hit:
        return Path(hit)
    for base in (Path('/usr/local/opt/llvm/bin'), Path('/opt/homebrew/opt/llvm/bin')):
        cand = base / name
        if cand.is_file():
            return cand
    if shutil.which('brew'):
        prefix = subprocess.run(['brew', '--prefix', 'llvm'], check=False, capture_output=True, text=True).stdout.strip()
        if prefix:
            cand = Path(prefix) / 'bin' / name
            if cand.is_file():
                return cand
    raise SystemExit(f'Missing LLVM tool: {name}')


def apply_peach_patches(module: Path) -> list[dict]:
    series = PATCH_DIR / 'series'
    if not series.is_file():
        raise SystemExit(f'Missing patch series: {series}')
    names = [ln.strip() for ln in series.read_text(encoding='utf-8').splitlines() if ln.strip() and not ln.startswith('#')]
    if sorted(names) != sorted(p.name for p in PATCH_DIR.glob('*.patch')):
        raise SystemExit('ath12k-peach/series does not match *.patch files')
    tree = module / 'out/ath12k-src'
    env = {**os.environ, 'GIT_CEILING_DIRECTORIES': str(module / 'out')}
    records = []
    for name in names:
        patch = PATCH_DIR / name
        text = patch.read_text(encoding='utf-8')
        targets = re.findall(r'^\+\+\+ b/(\S+)', text, re.M)
        if not targets:
            raise SystemExit(f'{name}: no target files found')
        for target in targets:
            if '..' in Path(target).parts or target.startswith('/'):
                raise SystemExit(f'{name}: unsafe patch target {target}')
            dst = tree / target
            if not dst.is_file():
                raise SystemExit(f'{name}: missing prepared target {dst}')
            if dst.is_symlink():
                data = dst.read_bytes()
                dst.unlink()
                dst.write_bytes(data)
        subprocess.run(['git', 'apply', '-p1', '--check', str(patch)], cwd=tree, env=env, check=True)
        subprocess.run(['git', 'apply', '-p1', str(patch)], cwd=tree, env=env, check=True)
        records.append({'name': name, 'sha256': hashlib.sha256(patch.read_bytes()).hexdigest(), 'targets': targets})
        print(f'Applied WCN7860 Peach patch: {name}')
    return records


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: build-opd2513-ath12k-wifi.py <Ath12kWifi dir> <output dir>')
    module = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    (out / 'build-report.json').unlink(missing_ok=True)
    raw = out / 'raw'
    raw.mkdir(exist_ok=True)

    core_scripts = os.environ.get('CORE_DIR')
    if core_scripts:
        sys.path.insert(0, str(Path(core_scripts) / 'scripts'))
    from kernel_target import TRIPLE

    for attempt in range(1, 4):
        res = subprocess.run(['bash', str(module / 'tools/fetch-sources.sh')], check=False)
        if res.returncode == 0:
            break
        if attempt == 3:
            raise SystemExit(f'Ath12kWifi tools/fetch-sources.sh failed after {attempt} attempts (rc={res.returncode})')
        print(f'Retrying Ath12kWifi tools/fetch-sources.sh ({attempt}/3) after rc={res.returncode}', file=sys.stderr)
        time.sleep(10)
    subprocess.run(['bash', str(module / 'tools/prepare.sh')], check=True)
    peach_patches = apply_peach_patches(module)

    clang = subprocess.run(['xcrun', '-f', 'clang'], check=True, capture_output=True, text=True).stdout.strip()
    resource = subprocess.run([clang, '-print-resource-dir'], check=True, capture_output=True, text=True).stdout.strip() + '/include'
    flags = [
        '-target', TRIPLE, '-mkernel', '-Os', '-g0', '-ffreestanding', '-fno-builtin', '-fno-common',
        '-fno-strict-aliasing', '-fwrapv', '-fno-stack-protector', '-Wno-incompatible-pointer-types',
        '-Wno-error', '-fno-delete-null-pointer-checks', '-mgeneral-regs-only', '-momit-leaf-frame-pointer',
        '-std=gnu11', '-w', f'-fmacro-prefix-map={module}=Ath12kWifi',
        '-DCONFIG_ATH12K_DEBUG', '-DCONFIG_CFG80211=1', '-DCONFIG_MAC80211=1',
        '-DCONFIG_MAC80211_STA_HASH_MAX_SIZE=0', '-DCONFIG_MAC80211_RC_DEFAULT=""',
        '-nostdinc', '-isystem', str(module / 'shim/libc'), '-isystem', resource, '-include', 'lx_pci.h',
        '-I', str(module / 'shim/include'), '-I', str(module / 'include'),
        '-I', str(module / 'out/pinned'), '-I', str(module / 'src'), '-I', str(module / 'out'),
    ]
    trees = {
        'ath12k': ['-I', str(module / 'out/ath12k-src'), '-I', str(module / 'out/ath12k-src/wifi7')],
        'mhi': ['-I', str(module / 'out/mhi-src')],
        'qmi': ['-I', str(module / 'out/os-src')],
        'mac80211': ['-I', str(module / 'out/mac80211')],
        'cfg80211': ['-I', str(module / 'out/cfg80211')],
        'generated': ['-I', str(module / 'out/cfg80211')],
        'crypto': ['-I', str(module / 'shim/crypto'), '-I', str(module / 'out/crypto')],
    }

    jobs = []
    for line in (module / 'tools/sources.txt').read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        tree, _, name = line.partition(':') if ':' in line else ('', '', line)
        if tree == 'ath12k':
            src = module / 'out/ath12k-src' / name
        elif tree == 'mhi':
            src = module / 'out/mhi-src' / name
        elif tree == 'qmi':
            src = module / 'out/os-src' / name
        elif tree in ('mac80211', 'cfg80211', 'crypto'):
            src = module / 'out' / tree / name
        elif tree == 'generated':
            src = module / 'out' / name
        else:
            src = module / name
        obj = out / (('w7_' if '/wifi7/' in str(src) else (tree + '_' if tree else '')) + src.stem + '.o')
        extra = list(trees.get(tree, trees['ath12k'] if name.startswith('src/') else []))
        if name.startswith('src/nw_cfg80211_') or name == 'src/nw_awdl_bridge.c':
            extra = trees['cfg80211']
        if name == 'src/nw_fils.c':
            extra = trees['mac80211']
        if name == 'src/nw_crypto_mac80211.c':
            extra = trees['crypto'] + trees['mac80211']
        if tree == 'crypto' and name == 'aes-siv.c':
            extra = [*extra, '-Daes_siv_encrypt=nw_aes_siv_encrypt', '-Daes_siv_decrypt=nw_aes_siv_decrypt']
        jobs.append((src, obj, extra))

    def build_one(job):
        src, obj, extra = job
        raw_obj = raw / obj.name
        deps = raw_obj.with_suffix('.d')
        cmd = [clang, '-c', *extra, *flags, '-MD', '-MF', str(deps), str(src), '-o', str(raw_obj)]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            sys.stderr.write(res.stderr)
            raise SystemExit(f'compile failed: {src}')
        obj.with_suffix('.command.json').write_text(json.dumps(cmd) + '\n', encoding='utf-8')
        return raw_obj

    with ThreadPoolExecutor(min(8, os.cpu_count() or 4)) as pool:
        raw_objects = list(pool.map(build_one, jobs))

    llvm_nm = find_llvm_tool('llvm-nm')
    llvm_objcopy = find_llvm_tool('llvm-objcopy')
    names = set()
    for ro in raw_objects:
        res = subprocess.run([str(llvm_nm), '-g', '--defined-only', str(ro)], check=True, capture_output=True, text=True)
        for line in res.stdout.splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[2] not in KEEP:
                names.add(parts[2])
    mapping = out / 'rename.txt'
    mapping.write_text(''.join(f'{n} _nwk{n}\n' for n in sorted(names)), encoding='utf-8')
    objs = [o for _, o, _ in jobs]
    for o in objs:
        shutil.copyfile(raw / o.name, o)
        subprocess.run([str(llvm_objcopy), f'--redefine-syms={mapping}', str(o)], check=True)
    (out / 'build-report.json').write_text(json.dumps({
        'runtime': 'mainline',
        'device': 'opd2513-wcn7860-peach',
        'peach_patches': peach_patches,
        'objects': len(objs),
        'renamed_symbols': len(names),
        'source_identity': json.loads((module / 'out/source-identity.json').read_text(encoding='utf-8')),
    }, indent=2) + '\n', encoding='utf-8')
    print(f'SUCCESS opd2513 Ath12kWifi (WCN7860 Peach): {len(objs)} objects, {len(peach_patches)} patches')


if __name__ == '__main__':
    main()
