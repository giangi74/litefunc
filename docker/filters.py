"""Writes function.bpf and service.bpf from Docker's seccomp list, while the image is built: filters.py <seccomp.json> <folder>

seccomp.json is seccomp/default.json of github.com/moby/profiles at commit 9ee3204f0d0cfa19ca2c6a7b0fcf5a2b353954ae,
unchanged, under the Apache License 2.0.
"""

import json
import platform
import sys
from pathlib import Path

import seccomp  # Debian's python3-seccomp

ACTIONS = {"SCMP_ACT_ALLOW", "SCMP_ACT_ERRNO"}
OPERATORS = {f"SCMP_CMP_{name}": getattr(seccomp, name) for name in ("NE", "LT", "LE", "EQ", "GE", "GT", "MASKED_EQ")}
ARCHES = {"amd64", "arm", "arm64", "ppc64le", "riscv64", "s390", "s390x", "x32", "x86"}
# what bubblewrap needs, and the service and its command must still be able to do
NESTING = ["clone", "mount", "pivot_root", "umount2", "unshare"]


def check(rule: dict) -> None:
    """Stops the build on what this translation does not know, also in a rule that it then skips."""
    arches = [a for part in ("includes", "excludes") for a in (rule.get(part) or {}).get("arches", [])]
    unknown = [rule["action"]] if rule["action"] not in ACTIONS else []
    unknown += [a["op"] for a in rule.get("args") or [] if a["op"] not in OPERATORS] + [a for a in arches if a not in ARCHES]
    if unknown:
        sys.exit(f"seccomp list: unknown {', '.join(unknown)}")


def build(profile: dict, extra: list[str], file: Path, arch: str) -> None:
    if profile["defaultAction"] != "SCMP_ACT_ERRNO":
        sys.exit(f"seccomp list: unknown default action {profile['defaultAction']}")
    rules = profile["syscalls"] + ([{"names": extra, "action": "SCMP_ACT_ALLOW"}] if extra else [])
    program, skipped = seccomp.SyscallFilter(seccomp.ERRNO(profile["defaultErrnoRet"])), []
    for rule in rules:
        check(rule)
        includes, excludes = rule.get("includes") or {}, rule.get("excludes") or {}
        # no capability is ever given; excluded capabilities and minKernel skip nothing
        if includes.get("caps") or arch in excludes.get("arches", []) or arch not in includes.get("arches", [arch]):
            continue
        action = seccomp.ALLOW if rule["action"] == "SCMP_ACT_ALLOW" else seccomp.ERRNO(rule.get("errnoRet", 1))
        # for SCMP_CMP_MASKED_EQ the value is the mask
        args = [seccomp.Arg(a["index"], OPERATORS[a["op"]], a["value"], a.get("valueTwo", 0)) for a in rule.get("args") or []]
        for name in rule["names"]:
            # below -1: a call that this processor does not have. -1, a name unknown to libseccomp, makes add_rule fail
            if seccomp.resolve_syscall(seccomp.Arch.NATIVE, name) < -1:
                skipped.append(name)
            else:
                program.add_rule(action, name, *args)
    with file.open("wb") as output:
        program.export_bpf(output)
    instructions = file.stat().st_size // 8
    print(f"{file.name}: {instructions} instructions, skipped: {' '.join(skipped)}")
    if instructions < 200:
        sys.exit(f"{file.name}: too short to be the whole list")


def main(source: str, folder: str) -> None:
    profile = json.loads(Path(source).read_text())
    arch = {"aarch64": "arm64", "x86_64": "amd64"}[platform.machine()]
    build(profile, [], Path(folder, "function.bpf"), arch)
    build(profile, NESTING, Path(folder, "service.bpf"), arch)


if __name__ == "__main__":
    main(*sys.argv[1:])
