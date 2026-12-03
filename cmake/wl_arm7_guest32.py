from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import json
import re
import subprocess

from wl_arm7_image import lower_image

parser = argparse.ArgumentParser()
parser.add_argument("--game", type=Path, required=True)
parser.add_argument("--build", type=Path, required=True)
parser.add_argument("--out", type=Path, required=True)
parser.add_argument("--llvm-bin", type=Path, required=True)
parser.add_argument("--lowerer", type=Path)
args = parser.parse_args()

game = args.game.resolve()
out = args.out.resolve()

out.mkdir(parents=True, exist_ok=True)

sources = sorted(
    list((game / "sub/lib/src").glob("wl_*.c"))
    + list((game / "sub/lib/src").glob("wmsp_*.c"))
)

assert sources, "Original ARM7 wireless sources missing"

includes = [
    args.build / "include",
    game / "sub/include",
    game / "sub/lib/include",
    game / "sub/lib/NitroSDK/include",
    game / "lib/include",
    game / "lib/NitroSDK/include",
    game / "include",
    game / "include/library",
]

flags = [
    "-target", "armv5-apple-darwin",
    "-ffreestanding",
    "-fno-builtin",
    "-fsigned-char",
    "-fno-short-enums",
    "-std=gnu89",
    "-DSDK_ARM7",
    "-DSDK_CODE_ARM",
    "-DSDK_FINALROM",
    "-O0", "-g",
    "-Xclang", "-disable-O0-optnone",
    "-Xclang", "-disable-llvm-passes",
]

flags += [
    "-I" + str(path)
    for path in includes
    if path.is_dir()
]



# Translate only source-proven ARM tail-jump veneers.
# No arbitrary assembly bodies are removed.
VENEER = re.compile(
    r"(?m)^[ \t]*asm[ \t]+"
    r"(?P<signature>[^{};]+?)"
    r"\s*\{\s*"
    r"ldr\s+pc\s*,\s*="
    r"(?P<target>[A-Za-z_]\w*)"
    r"\s*;?\s*\}",
)

generated_dir = out / "generated"
generated_dir.mkdir(exist_ok=True)


def adapt_member(source):
    original = source.read_text()
    aliases = {}
    evidence = []

    def translate(match):
        signature = match["signature"].strip()
        target = match["target"]

        name = re.search(
            r"\b([A-Za-z_]\w*)\s*\(",
            signature
        )

        assert name, signature
        veneer = name[1]

        assert veneer.startswith("__VENEER_"), veneer
        assert veneer != target
        assert veneer not in aliases

        aliases[veneer] = target

        evidence.append({
            "veneer": veneer,
            "target": target,
            "signature": signature,
        })

        # Preserve the ARM32 declaration and identity. Destination types may
        # differ at the C level; a provider must resolve the machine ABI.
        return signature + ";"

    adapted = VENEER.sub(translate, original)

    if not evidence:
        return source, evidence

    generated = generated_dir / source.name

    generated.write_text(
        f'#line 1 "{source}"\n'
        + adapted
    )

    return generated, evidence


def compile_member(source):
    ir = out / (source.stem + ".ll")
    log = out / (source.stem + ".log")

    ir.unlink(missing_ok=True)

    adapted_source, veneers = adapt_member(source)

    command = [
        str(args.llvm_bin / "clang"),
        *flags,
        "-S",
        "-emit-llvm",
        "-iquote", str(source.parent),
        str(adapted_source),
        "-o", str(ir),
    ]

    process = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    log.write_text(process.stdout)

    success = process.returncode == 0 and ir.exists()

    if success:
        content = ir.read_text()
        success = (
            'target datalayout' in content
            and 'target triple' in content
        )

    return {
        "member": source.name,
        "veneers": veneers,
        "sha256": hashlib.sha256(
            source.read_bytes()
        ).hexdigest(),
        "success": success,
        "exit": process.returncode,
        "command": command,
        "generated_sha256": hashlib.sha256(adapted_source.read_bytes()).hexdigest(),
        "diagnostics": [
            line for line in process.stdout.splitlines()
            if "error:" in line
        ][:4],
    }


with ThreadPoolExecutor(max_workers=4) as pool:
    results = list(pool.map(compile_member, sources))

for result in results:
    status = "PASS" if result["success"] else "BLOCKED"

    print(f'{status}: {result["member"]}')

    for veneer in result["veneers"]:
        print(f'    VENEER: {veneer["veneer"]} -> {veneer["target"]}')

    for diagnostic in result["diagnostics"]:
        print(f"    {diagnostic}")

# Keep per-member signatures: the same destination can have distinct original
# declarations. This is a closure input, never an assertion of ABI admission.
(out / "veneer-aliases.json").write_text(json.dumps({
    "version": 1,
    "provider_admitted": False,
    "members": {r["member"]: r["veneers"] for r in results if r["veneers"]},
}, indent=2) + "\n")

passed = sum(r["success"] for r in results)

evidence = {
    "stage": "ARM32 LLVM IR frontend",
    "members": len(results),
    "passed": passed,
    "blocked": len(results) - passed,
    "provider_admitted": False,
    "results": results,
}

(out / "evidence.json").write_text(
    json.dumps(evidence, indent=2) + "\n"
)

print()
print(f"ARM7 wireless members: {len(results)}")
print(f"Frontend passed: {passed}")
print("Translated veneers:", sum(len(r["veneers"]) for r in results))
print(f"Frontend blocked: {len(results) - passed}")
print(f"Evidence: {out / 'evidence.json'}")

if passed == len(results) and args.lowerer:
    for artifact in ("image-evidence.json", "wireless-audit.a"):
        (out / artifact).unlink(missing_ok=True)
    lower_image(game, out, args.llvm_bin.resolve(), args.lowerer.resolve(), results)

raise SystemExit(0 if passed == len(results) else 1)
