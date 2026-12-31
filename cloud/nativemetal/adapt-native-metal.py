#!/usr/bin/env python3
"""Adapt NativeMetal @5620c196 (iceland/a840-main) to the release plugin build rules.

UniXNU's build-native-metal-plugin.py compiles the arm64e plugin with -fno-exceptions,
-fno-objc-exceptions and -fno-rtti, and then rejects objc_sync/@synchronized imports and
exception personality symbols.  NativeMetal 5620c196 was authored before that audit and
still carries three constructs the release build cannot accept:

1. cpp/pm4-a740/src/emitter.cpp: try/catch blocks (rejected with -fno-exceptions).
2. cpp/air-to-nir/src/ir3_pipeline.cpp: nir_lower_small_const_arrays(), absent from the
   pinned Mesa 85fda3b3 compiler headers the plugin links against.
3. objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm: NMV2SyntheticDrawable uses
   @synchronized(self) (pulls in _objc_sync_*), replace it with the file's own NMV2_LOCK.

The script is idempotent.  Usage: adapt-native-metal.py <NativeMetal checkout>
"""
import sys
from pathlib import Path


def guard_try_catch(emitter: Path) -> None:
    text = emitter.read_text(encoding="utf-8")
    if "#if defined(__cpp_exceptions)" in text:
        print("emitter.cpp: try/catch blocks already guarded")
        return
    lines = text.splitlines(keepends=True)
    out = []
    i = 0
    n = len(lines)
    guarded = 0
    while i < n:
        if lines[i].strip() == "try {":
            out.append("#if defined(__cpp_exceptions)\n")
            out.append(lines[i])
            out.append("#endif\n")
            guarded += 1
            i += 1
        elif lines[i].strip().startswith("} catch ("):
            out.append("#if defined(__cpp_exceptions)\n")
            while i < n and lines[i].strip() != "}":
                out.append(lines[i])
                i += 1
            if i < n:
                out.append(lines[i])
                i += 1
            out.append("#endif\n")
        else:
            out.append(lines[i])
            i += 1
    if guarded < 2:
        raise SystemExit(f"emitter.cpp: expected >=2 try blocks, found {guarded}")
    emitter.write_text("".join(out), encoding="utf-8")
    print(f"emitter.cpp: guarded {guarded} try/catch blocks")


def drop_missing_nir_lower(ir3: Path) -> None:
    text = ir3.read_text(encoding="utf-8")
    target = "    nir_lower_small_const_arrays(nir, 16);\n"
    if target not in text:
        if "nir_lower_small_const_arrays(" in text:
            raise SystemExit("ir3_pipeline.cpp: unexpected nir_lower_small_const_arrays call shape")
        print("ir3_pipeline.cpp: nir_lower_small_const_arrays already absent")
        return
    text = text.replace(
        target,
        "    // nir_lower_small_const_arrays is absent in upstream Mesa 85fda3b3; local arrays are lowered below.\n",
        1,
    )
    ir3.write_text(text, encoding="utf-8")
    print("ir3_pipeline.cpp: removed nir_lower_small_const_arrays call")


def replace_synchronized(mm: Path) -> None:
    text = mm.read_text(encoding="utf-8")
    old_ivar = "    BOOL _presented;\n    NSMutableArray<MTLDrawablePresentedHandler> *_handlers;\n}"
    new_ivar = "    BOOL _presented;\n    NSMutableArray<MTLDrawablePresentedHandler> *_handlers;\n    NMV2Lock _lock;\n}"
    if new_ivar not in text:
        if text.count(old_ivar) != 1:
            raise SystemExit(f"NativeAdrenoMetalV2.mm: ivar anchor count {text.count(old_ivar)}")
        text = text.replace(old_ivar, new_ivar, 1)
    count = text.count("    @synchronized(self) {")
    if count:
        text = text.replace("    @synchronized(self) {", "    NMV2_LOCK(self) {")
    leftover = [ln for ln in text.splitlines() if "@synchronized(" in ln and not ln.lstrip().startswith("//")]
    if leftover:
        raise SystemExit(f"NativeAdrenoMetalV2.mm: @synchronized remains: {leftover[:5]}")
    mm.write_text(text, encoding="utf-8")
    print(f"NativeAdrenoMetalV2.mm: replaced {count} @synchronized(self) blocks with NMV2_LOCK(self)")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    nm = Path(sys.argv[1]).resolve()
    guard_try_catch(nm / "cpp/pm4-a740/src/emitter.cpp")
    drop_missing_nir_lower(nm / "cpp/air-to-nir/src/ir3_pipeline.cpp")
    replace_synchronized(nm / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm")


if __name__ == "__main__":
    main()
