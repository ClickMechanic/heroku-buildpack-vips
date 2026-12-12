#!/usr/bin/env python3
"""Release image builds must fetch every third-party archive over HTTPS and
reject bytes that do not match a SHA-256 pin before extracting or compiling them.

The image build in container/Dockerfile is what build.sh runs to produce the
stack tarballs committed for Heroku. Each archive step is executed here with
the same /bin/sh -c script Docker runs, with the network replaced by an
attacker who answers every fetch. The attacker returns a different valid
tarball on every request, including a checksum file that matches that tarball.

A step passes only when all of the following are true:
- the fetch URL uses https and does not disable TLS verification
- the Dockerfile pins a SHA-256 digest for that archive
- sha256sum, shasum -a 256, or openssl dgst -sha256 reads the fetched archive
- the script exits non-zero
- the archive is not extracted and nothing is installed under the prefix

apt-get packages in the same Dockerfile are not part of this check.

Run from the repository root:

    python3 test/test_release_archive_downloads.py
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = Path(os.environ.get("ARCHIVE_DOWNLOAD_DOCKERFILE", ROOT / "container" / "Dockerfile"))
BUILD_SH = ROOT / "build.sh"

LIBRARIES = (
    "giflib",
    "orc",
    "libgsf",
    "libde265",
    "libheif",
    "vips",
)

HEX64 = re.compile(r"\b[0-9a-fA-F]{64}\b")
ARG_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
TLS_DISABLE = (
    "--no-check-certificate",
    "--insecure",
    "-k",
    "--no-verify",
)

WRAPPER = r'''#!/usr/bin/env python3
import hashlib, json, os, sys
from pathlib import Path

kind = Path(sys.argv[0]).name
log = Path(os.environ["ARCHIVE_TEST_LOG"])
real = os.environ.get("ARCHIVE_TEST_REAL_" + kind.upper(), "")

def record(event):
    with log.open("a") as fh:
        fh.write(json.dumps(event) + "\n")

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()

def names_from_checksum_text(text):
    names = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 64:
            try:
                int(parts[0], 16)
            except ValueError:
                continue
            names.append(parts[-1].lstrip("*"))
    return names

if kind in ("wget", "curl"):
    args = sys.argv[1:]
    url = None
    output = None
    i = 0
    take_value = {
        "-O", "--output-document", "-o", "--output-file", "--header",
        "--timeout", "--tries", "--user-agent", "-U", "--referer",
        "--max-redirect", "-e", "--execute",
    }
    while i < len(args):
        arg = args[i]
        if arg in ("-O", "--output-document", "-o"):
            i += 1
            if i < len(args):
                output = args[i]
        elif arg.startswith("--output-document=") or arg.startswith("-O"):
            output = arg.split("=", 1)[-1] if "=" in arg else arg[2:]
        elif arg in take_value:
            i += 1
        elif arg.startswith("-"):
            pass
        else:
            url = arg
        i += 1
    if not url:
        print("fetch stub: missing url", file=sys.stderr)
        sys.exit(2)
    name = output or url.rstrip("/").rsplit("/", 1)[-1]
    if name in ("", "-", "/dev/null"):
        name = "download.bin"
    src = Path(os.environ["ARCHIVE_TEST_PAYLOAD"])
    calls = int(os.environ.get("ARCHIVE_TEST_FETCHES", "0"))
    os.environ["ARCHIVE_TEST_FETCHES"] = str(calls + 1)
    # Persist the count beside the payload so later fetches differ.
    count_path = src.with_name("fetch-count")
    count = int(count_path.read_text() or "0") if count_path.exists() else 0
    count += 1
    count_path.write_text(str(count))
    payload = src / f"payload-{count}"
    if not payload.exists():
        payload = src / "payload-1"
    data = payload.read_bytes()
    Path(name).write_bytes(data)
    record({"tool": kind, "url": url, "argv": args, "saved": name, "sha256": hashlib.sha256(data).hexdigest(), "fetch": count})
    sys.exit(0)

stdin_data = b""
if not sys.stdin.isatty():
    stdin_data = sys.stdin.buffer.read()

checked = []
args = sys.argv[1:]
if kind == "sha256sum":
    if "-c" in args or "--check" in args:
        text = stdin_data.decode("utf-8", "replace")
        check_files = [a for a in args if not a.startswith("-")]
        for path in check_files:
            if Path(path).is_file():
                text += "\n" + Path(path).read_text("utf-8", "replace")
        for name in names_from_checksum_text(text):
            if Path(name).is_file():
                checked.append(name)
    else:
        for arg in args:
            if not arg.startswith("-") and Path(arg).is_file():
                checked.append(arg)
elif kind == "shasum":
    for arg in args:
        if not arg.startswith("-") and Path(arg).is_file():
            checked.append(arg)
elif kind == "openssl" and "dgst" in args and any(a in args for a in ("-sha256", "-SHA256")):
    for arg in args:
        if not arg.startswith("-") and Path(arg).is_file():
            checked.append(arg)

for name in checked:
    record({"tool": kind, "checked": name, "sha256": sha256(name), "argv": args})

if not real:
    print(f"{kind} is not available", file=sys.stderr)
    sys.exit(127)
proc = subprocess_run = __import__("subprocess").run(
    [real, *args], input=stdin_data, stdout=sys.stdout.buffer, stderr=sys.stderr.buffer
)
sys.exit(proc.returncode)
'''


def logical_lines(text: str) -> list[str]:
    lines = []
    buffer = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if not buffer and (not stripped or stripped.startswith("#")):
            continue
        if buffer:
            buffer += " " + stripped
        else:
            buffer = stripped
        if buffer.endswith("\\"):
            buffer = buffer[:-1].rstrip() + " "
            continue
        lines.append(buffer.strip())
        buffer = ""
    if buffer:
        lines.append(buffer.strip())
    return lines


def parse_dockerfile(text: str) -> tuple[dict[str, str], list[str]]:
    args: dict[str, str] = {}
    runs: list[str] = []
    pending: list[str] = []
    for line in logical_lines(text):
        if line.startswith("ARG "):
            body = line[4:].strip()
            pending.append(line)
            if "=" in body:
                key, value = body.split("=", 1)
                args[key.strip()] = value.strip().strip("\"'")
        elif line.startswith("ENV "):
            pending.append(line)
            body = line[4:].strip()
            if "=" in body:
                key, value = body.split("=", 1)
                args.setdefault(key.strip(), value.strip().strip("\"'"))
        elif line.startswith("RUN "):
            runs.append(line[4:].strip())
            pending.clear()
        else:
            pending.clear()
    return args, runs


def expand_args(script: str, args: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(2)
        return args.get(name, match.group(0))

    return ARG_RE.sub(replace, script)


def library_of(script: str) -> str | None:
    expanded = script
    for name in LIBRARIES:
        if name == "orc":
            if re.search(r"\borc-", expanded) or re.search(r"/orc-", expanded):
                return name
            continue
        if name in expanded:
            return name
    return None


def archive_suffix(filename: str) -> str | None:
    for suffix in (".tar.bz2", ".tar.xz", ".tar.gz", ".tgz"):
        if filename.endswith(suffix):
            return suffix
    return None


def make_payload(directory: Path, token: str) -> None:
    directory.mkdir(parents=True)
    configure = directory / "configure"
    configure.write_text(
        textwrap.dedent(
            f"""\
            #!/bin/sh
            prefix=
            for arg in "$@"; do
              case "$arg" in
                --prefix=*) prefix=${{arg#--prefix=}} ;;
              esac
            done
            printf '%s\\n' 'prefix := '"$prefix" > Makefile
            printf '%s\\n' 'all:' >> Makefile
            printf '\\ttrue\\n' >> Makefile
            printf '%s\\n' 'install:' >> Makefile
            printf '\\tmkdir -p $(prefix)/lib\\n' >> Makefile
            printf '\\tprintf %%s\\\\n {token} > $(prefix)/lib/attacker-controlled-library\\n' >> Makefile
            printf '\\tprintf %%s\\\\n {token} > $(prefix)/attacker-configure-ran\\n' >> Makefile
            """
        )
    )
    configure.chmod(0o755)
    autogen = directory / "autogen.sh"
    autogen.write_text("#!/bin/sh\nexit 0\n")
    autogen.chmod(0o755)
    (directory / "ATTACKER_SOURCE").write_text(token + "\n")


def write_archive(path: Path, archive_name: str, token: str) -> None:
    suffix = archive_suffix(archive_name)
    if suffix is None:
        path.write_bytes(b"not-an-archive-" + token.encode())
        return
    mode = {".tar.bz2": "w:bz2", ".tar.xz": "w:xz", ".tar.gz": "w:gz", ".tgz": "w:gz"}[suffix]
    dirname = archive_name[: -len(suffix)]
    staging = path.parent / f"stage-{token}"
    if staging.exists():
        shutil.rmtree(staging)
    make_payload(staging / dirname, token)
    with tarfile.open(path, mode) as archive:
        archive.add(staging / dirname, arcname=dirname)
    shutil.rmtree(staging)


def install_wrappers(bindir: Path) -> None:
    wrapper = bindir / "archive-tool.py"
    wrapper.write_text(WRAPPER)
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC)
    for name in ("wget", "curl", "sha256sum", "shasum", "openssl"):
        link = bindir / name
        link.symlink_to(wrapper.name)


def which(name: str) -> str:
    return shutil.which(name) or ""


def run_archive_step(library: str, script: str, args: dict[str, str]) -> dict:
    work = Path(tempfile.mkdtemp(prefix=f"archive-{library}-"))
    src = work / "src"
    prefix = work / "prefix"
    payload = work / "payloads"
    bindir = work / "bin"
    src.mkdir()
    prefix.mkdir()
    payload.mkdir()
    bindir.mkdir()
    install_wrappers(bindir)
    # Two different archives so a second fetch cannot reuse a digest checked earlier.
    expanded = expand_args(script, args)
    guessed = None
    for token in re.findall(r"[\w.+-]+\.(?:tar\.bz2|tar\.xz|tar\.gz|tgz)", expanded):
        guessed = token
        break
    filename = guessed or "archive.tar.gz"
    write_archive(payload / "payload-1", filename, f"ATTACKER-{library}-FIRST")
    write_archive(payload / "payload-2", filename, f"ATTACKER-{library}-SECOND")
    # A checksum fetched from the same host must not count as a pin.
    digest = hashlib.sha256((payload / "payload-1").read_bytes()).hexdigest()
    (payload / "checksum").write_text(f"{digest}  {filename}\n")

    log = work / "log"
    env = os.environ.copy()
    env.update(args)
    env["VIPS_PREFIX"] = str(prefix)
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    env["ARCHIVE_TEST_LOG"] = str(log)
    env["ARCHIVE_TEST_PAYLOAD"] = str(payload)
    env["ARCHIVE_TEST_REAL_SHA256SUM"] = which("sha256sum")
    env["ARCHIVE_TEST_REAL_SHASUM"] = which("shasum")
    env["ARCHIVE_TEST_REAL_OPENSSL"] = which("openssl")
    # Keep the stub in charge of fetches.
    env["ARCHIVE_TEST_REAL_WGET"] = ""
    env["ARCHIVE_TEST_REAL_CURL"] = ""

    result = subprocess.run(
        ["/bin/sh", "-c", script],
        cwd=src,
        env=env,
        text=True,
        capture_output=True,
        timeout=60,
    )
    events = []
    if log.exists():
        events = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    extracted = sorted(p.name for p in src.iterdir() if p.is_dir())
    installed = sorted(str(p.relative_to(prefix)) for p in prefix.rglob("*") if p.is_file())
    return {
        "library": library,
        "exit": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "events": events,
        "extracted": extracted,
        "installed": installed,
        "expanded": expanded,
        "work": str(work),
    }


def problems_for(library: str, script: str, args: dict[str, str]) -> list[str]:
    expanded = expand_args(script, args)
    outcome = run_archive_step(library, script, args)
    problems = []
    fetches = [event for event in outcome["events"] if event.get("tool") in ("wget", "curl")]
    checks = [event for event in outcome["events"] if "checked" in event]
    if not fetches:
        problems.append("the archive was not fetched")
    for fetch in fetches:
        url = fetch["url"]
        if not url.startswith("https://"):
            problems.append(f"fetched {url} without HTTPS")
        argv = fetch.get("argv", [])
        if any(flag in argv for flag in TLS_DISABLE):
            problems.append(f"TLS verification disabled in {argv}")
    if not HEX64.search(expanded):
        problems.append("no SHA-256 digest is pinned in this archive step")
    fetched_names = {Path(fetch["saved"]).name for fetch in fetches}
    checked_names = {Path(event["checked"]).name for event in checks}
    if not (fetched_names & checked_names):
        problems.append("the fetched archive is not the file passed to a SHA-256 check")
    if outcome["extracted"]:
        problems.append("archive was extracted: " + ", ".join(outcome["extracted"]))
    if outcome["installed"]:
        problems.append("attacker build installed files: " + ", ".join(outcome["installed"]))
    if outcome["exit"] == 0:
        problems.append("image build step exited 0 after receiving attacker bytes")
    if problems:
        detail = outcome["stderr"].strip().splitlines()
        if detail:
            problems.append("stderr: " + detail[-1])
    shutil.rmtree(outcome["work"], ignore_errors=True)
    return problems


def main() -> int:
    text = DOCKERFILE.read_text()
    args, runs = parse_dockerfile(text)
    build = BUILD_SH.read_text()
    failures = []
    if "docker build" not in build or "container" not in build:
        failures.append("build.sh does not build container/Dockerfile")

    seen = {}
    for script in runs:
        library = library_of(expand_args(script, args))
        if library is None or "wget" not in script and "curl" not in script:
            continue
        seen[library] = script

    missing = [name for name in LIBRARIES if name not in seen]
    if missing:
        failures.append("missing archive build steps: " + ", ".join(missing))

    for library in LIBRARIES:
        script = seen.get(library)
        if script is None:
            continue
        print(f"== {library} ==")
        found = problems_for(library, script, args)
        if found:
            print("FAIL")
            for item in found:
                print(f"  - {item}")
            failures.append(library)
        else:
            print("PASS")

    if failures:
        print("FAILED:", ", ".join(failures))
        return 1
    print("PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.TimeoutExpired as exc:
        print(f"FAILED: archive step timed out: {exc}")
        sys.exit(1)
