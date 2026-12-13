#!/usr/bin/env python3
"""SVG documents with nested internal references must finish inside a resource bound.

The heroku-16 and heroku-18 artifacts in build/ are what bin/compile installs.
They load SVG through librsvg from the stack image (librsvg 2.40) unless a
librsvg shared library is shipped inside the artifact itself. A few-kilobyte
document of nested pattern or use references must not keep the process running
or growing without a bound. Dropping SVG support satisfies the same property:
those loads must fail quickly instead of rendering.

This test fails while that unbounded render is still what the artifacts do.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path(os.environ.get("SVG_LIMIT_CACHE", "/tmp/svg-reference-limit-cache"))
DRIVER_SRC = Path(__file__).resolve().parent / "svg_load_driver.c"

# A fixed loader stops on its own. The nested documents below do not finish
# on librsvg 2.40 inside this window, and they do finish well under it when
# references are bounded or SVG loading is refused.
TIME_LIMIT_SEC = 20
RSS_LIMIT_KB = 512 * 1024

# Stack packages `apt-get install librsvg2-dev` resolves to on the Ubuntu
# releases those Heroku images are built from, plus the shared libraries the
# committed libvips binaries need in order to start and to parse SVG.
PACKAGES = {
    "16": [
        ("http://security.ubuntu.com/ubuntu/pool/main/libr/librsvg/librsvg2-2_2.40.13-3ubuntu0.2_amd64.deb",
         "9b1980f43acaef1e230e4df63c86f1e0ff177fa8e91bcb76cafe1a64f661b13c"),
        ("http://security.ubuntu.com/ubuntu/pool/main/libx/libxml2/libxml2_2.9.3+dfsg1-1ubuntu0.7_amd64.deb",
         "2a29a734f81933bc64ed06d3953622af232cff7ce5fe041621003e7fc362de1b"),
        ("http://security.ubuntu.com/ubuntu/pool/main/i/icu/libicu55_55.1-7ubuntu0.5_amd64.deb",
         "5c7ab6a4e0850d20c35b0c3c23f15948e685227e85d76d2eb2afd186e6efe4ed"),
        ("http://security.ubuntu.com/ubuntu/pool/main/libp/libpng/libpng12-0_1.2.54-1ubuntu1.1_amd64.deb",
         "9d938a376dafd1668827ceeb742f18b164c390e53774b06eaaf644713b6ffb25"),
        ("http://archive.ubuntu.com/ubuntu/pool/main/libc/libcroco/libcroco3_0.6.12-2_amd64.deb",
         "02bea4a618bb3b069106357b8f487ac25ae5c3e4942cf1d325eeadcbac117fb5"),
        ("http://security.ubuntu.com/ubuntu/pool/main/p/poppler/libpoppler-glib8_0.62.0-2ubuntu2.14_amd64.deb",
         "aa6ed90490c466495c523226fb7a2fa0f5e833bf5b4652dda691b66c3f152862"),
        ("http://security.ubuntu.com/ubuntu/pool/main/p/poppler/libpoppler73_0.62.0-2ubuntu2.14_amd64.deb",
         "b2527a8386f1e7ffbf66d7df474dbe25bc7877c0ade08bd09ab71387a4a23c83"),
        ("http://security.ubuntu.com/ubuntu/pool/main/t/tiff/libtiff5_4.0.9-5ubuntu0.10_amd64.deb",
         "66aa05b2f59644fe68f36bcb01cba7f50e5895609c102981dd8ae783f13b2518"),
        ("http://archive.ubuntu.com/ubuntu/pool/main/j/jbigkit/libjbig0_2.1-3.1build1_amd64.deb",
         "f19d3e72dad9a418ca71ef58ee94b258616abbdbab3d1c5e2ed98fb8f14622a8"),
    ],
    "18": [
        ("http://security.ubuntu.com/ubuntu/pool/main/libr/librsvg/librsvg2-2_2.40.20-2ubuntu0.2_amd64.deb",
         "0e77cc152d16a12f5ada1337c2a86828e0fd14b7320c8ff31db18192f74ae819"),
        ("http://archive.ubuntu.com/ubuntu/pool/main/libc/libcroco/libcroco3_0.6.12-2_amd64.deb",
         "02bea4a618bb3b069106357b8f487ac25ae5c3e4942cf1d325eeadcbac117fb5"),
        ("http://security.ubuntu.com/ubuntu/pool/main/p/poppler/libpoppler-glib8_0.62.0-2ubuntu2.14_amd64.deb",
         "aa6ed90490c466495c523226fb7a2fa0f5e833bf5b4652dda691b66c3f152862"),
        ("http://security.ubuntu.com/ubuntu/pool/main/p/poppler/libpoppler73_0.62.0-2ubuntu2.14_amd64.deb",
         "b2527a8386f1e7ffbf66d7df474dbe25bc7877c0ade08bd09ab71387a4a23c83"),
        ("http://security.ubuntu.com/ubuntu/pool/main/t/tiff/libtiff5_4.0.9-5ubuntu0.10_amd64.deb",
         "66aa05b2f59644fe68f36bcb01cba7f50e5895609c102981dd8ae783f13b2518"),
        ("http://archive.ubuntu.com/ubuntu/pool/main/j/jbigkit/libjbig0_2.1-3.1build1_amd64.deb",
         "f19d3e72dad9a418ca71ef58ee94b258616abbdbab3d1c5e2ed98fb8f14622a8"),
        ("http://archive.ubuntu.com/ubuntu/pool/main/libw/libwebp/libwebp6_0.6.1-2_amd64.deb",
         "1d511ce73cd75e91af76478bea04a08310dccda203f95af26cda6eb383b0651f"),
    ],
}


def nested_use_svg(depth, fanout):
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" width="8" height="8"><defs>',
        '<g id="g0"><rect width="8" height="8" fill="#222"/></g>',
    ]
    for i in range(1, depth + 1):
        uses = "".join(
            '<use xlink:href="#g%d"/>' % (i - 1) for _ in range(fanout)
        )
        parts.append('<g id="g%d">%s</g>' % (i, uses))
    parts.append('</defs><use xlink:href="#g%d"/></svg>' % depth)
    return "".join(parts)


def nested_pattern_svg(depth, fanout):
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><defs>',
        '<pattern id="p0" width="2" height="2" patternUnits="userSpaceOnUse">'
        '<rect width="2" height="2" fill="#111"/></pattern>',
    ]
    for i in range(1, depth + 1):
        rects = "".join(
            '<rect width="1" height="1" fill="url(#p%d)"/>' % (i - 1)
            for _ in range(fanout)
        )
        parts.append(
            '<pattern id="p%d" width="8" height="8" patternUnits="userSpaceOnUse">%s</pattern>'
            % (i, rects)
        )
    parts.append('</defs><rect width="8" height="8" fill="url(#p%d)"/></svg>' % depth)
    return "".join(parts)


BENIGN_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">'
    '<rect width="8" height="8" fill="#000"/></svg>'
)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(url, digest, dest):
    if dest.exists() and sha256(dest) == digest:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".partial")
    urllib.request.urlretrieve(url, tmp)
    got = sha256(tmp)
    if got != digest:
        tmp.unlink(missing_ok=True)
        raise SystemExit("checksum mismatch for %s" % url)
    tmp.replace(dest)


def extract_debs(stack):
    root = CACHE / ("stack-" + stack)
    marker = root / ".complete"
    if marker.exists():
        return root
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    for url, digest in PACKAGES[stack]:
        deb = CACHE / "debs" / Path(url).name
        fetch(url, digest, deb)
        subprocess.check_call(["dpkg-deb", "-x", str(deb), str(root)])
    marker.write_text("ok\n")
    return root


def library_dirs(tree):
    dirs = []
    for base in (tree,):
        if not base.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            if any(name.startswith("lib") and ".so" in name for name in filenames):
                dirs.append(dirpath)
    return dirs


def bundled_librsvg(prefix):
    lib = prefix / "lib"
    if not lib.exists():
        return False
    return any(lib.glob("librsvg-2.so*"))


def ldd_missing(binary, env):
    out = subprocess.check_output(["ldd", str(binary)], env=env, text=True)
    missing = []
    for line in out.splitlines():
        if "not found" in line:
            missing.append(line.strip())
    return missing


def run_bounded(cmd, env, limit):
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    peak = 0
    rsvg_paths = set()

    def watch():
        nonlocal peak
        while proc.poll() is None:
            try:
                status = Path("/proc/%d/status" % proc.pid).read_text()
                for line in status.splitlines():
                    if line.startswith("VmRSS:"):
                        peak = max(peak, int(line.split()[1]))
                maps = Path("/proc/%d/maps" % proc.pid).read_text(errors="replace")
                for line in maps.splitlines():
                    if "librsvg-2.so" in line:
                        rsvg_paths.add(line.split()[-1])
            except (FileNotFoundError, ProcessLookupError, IndexError, ValueError):
                pass
            time.sleep(0.05)

    thread = threading.Thread(target=watch)
    thread.start()
    started = time.monotonic()
    try:
        stdout, stderr = proc.communicate(timeout=limit)
        elapsed = time.monotonic() - started
        thread.join()
        return {
            "exit": proc.returncode,
            "elapsed": elapsed,
            "rss_kb": peak,
            "stderr": stderr.decode("utf-8", "replace")[-500:],
            "rsvg": sorted(rsvg_paths),
            "timed_out": False,
        }
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        thread.join()
        return {
            "exit": None,
            "elapsed": time.monotonic() - started,
            "rss_kb": peak,
            "stderr": "",
            "rsvg": sorted(rsvg_paths),
            "timed_out": True,
        }


class Failure(Exception):
    pass


def expect_bounded(label, result, allow_error):
    if result["timed_out"]:
        raise Failure(
            "%s still running after %ss (rss %s KiB)"
            % (label, TIME_LIMIT_SEC, result["rss_kb"])
        )
    if result["rss_kb"] > RSS_LIMIT_KB:
        raise Failure(
            "%s used %s KiB, over the %s KiB bound"
            % (label, result["rss_kb"], RSS_LIMIT_KB)
        )
    if result["exit"] is None or result["exit"] < 0:
        raise Failure("%s died on signal (%s)" % (label, result["exit"]))
    if not allow_error and result["exit"] != 0:
        raise Failure(
            "%s failed (exit %s): %s" % (label, result["exit"], result["stderr"])
        )


def prepare_stack(stack, work):
    tarball = ROOT / "build" / ("heroku-%s.tar.gz" % stack)
    if not tarball.exists():
        return None
    prefix = work / ("heroku-" + stack)
    with tarfile.open(tarball) as tar:
        tar.extractall(prefix)
    stack_root = extract_debs(stack)
    # Artifact libraries win, so a librsvg shipped in the tarball is the one
    # that renders. Otherwise the stack image's librsvg is the one bin/compile
    # leaves the dyno to load.
    dirs = [str(prefix / "lib")] + library_dirs(stack_root)
    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = ":".join(dirs)
    vips = prefix / "bin" / "vips"
    missing = ldd_missing(vips, env)
    if missing:
        raise Failure("heroku-%s vips is missing libraries: %s" % (stack, missing))
    config = subprocess.check_output(
        [str(vips), "--vips-config"], env=env, text=True
    )
    svg = "SVG load with librsvg-2.0: yes" in config
    ldd = subprocess.check_output(["ldd", str(vips)], env=env, text=True)
    resolved = ""
    for line in ldd.splitlines():
        if "librsvg-2.so" in line and "=>" in line:
            resolved = line.split("=>", 1)[1].split("(")[0].strip()
    driver = None
    if svg:
        driver = work / ("svg-load-driver-" + stack)
        subprocess.check_call(
            [
                "cc",
                "-I%s" % (prefix / "include"),
                *subprocess.check_output(
                    ["pkg-config", "--cflags", "glib-2.0"], text=True
                ).split(),
                "-o",
                str(driver),
                str(DRIVER_SRC),
                "-L%s" % (prefix / "lib"),
                "-lvips",
                *subprocess.check_output(
                    ["pkg-config", "--libs", "gobject-2.0"], text=True
                ).split(),
            ],
            env=env,
        )
    return {
        "env": env,
        "vips": vips,
        "thumbnail": prefix / "bin" / "vipsthumbnail",
        "driver": driver,
        "svg": svg,
        "prefix": prefix,
        "stack_root": stack_root,
        "librsvg": resolved,
    }


def assert_librsvg_is_product(stack, ctx):
    if not ctx["svg"]:
        return
    path = ctx["librsvg"]
    if not path:
        raise Failure("heroku-%s did not resolve librsvg while SVG is enabled" % stack)
    if bundled_librsvg(ctx["prefix"]):
        if not path.startswith(str(ctx["prefix"])):
            raise Failure(
                "heroku-%s loaded %s instead of the librsvg in the artifact" % (stack, path)
            )
    elif not path.startswith(str(ctx["stack_root"])):
        raise Failure(
            "heroku-%s loaded %s instead of the stack librsvg" % (stack, path)
        )


def check_stack(stack, docs, work):
    ctx = prepare_stack(stack, work)
    if ctx is None:
        print("heroku-%s artifact absent; stack is not shipped" % stack)
        return
    env = ctx["env"]
    cases = []
    if ctx["driver"]:
        for mode in ("file", "buffer", "string", "source"):
            cases.append((mode, [str(ctx["driver"]), mode]))
    cases.append(("thumbnail", [str(ctx["thumbnail"]), "-s", "8", "-o"]))

    for mode, cmd in cases:
        # Every loader must bound nested <use> references. Pattern fills are
        # the other expansion and share the render with file and buffer loads.
        names = ["benign", "use"]
        if mode in ("file", "buffer"):
            names.append("pattern")
        for name in names:
            doc = docs[name]
            out = work / ("%s-%s-%s.png" % (stack, mode, name))
            if mode == "thumbnail":
                full = cmd + [str(out), str(doc)]
            else:
                full = cmd + [str(doc), str(out)]
            label = "heroku-%s %s %s" % (stack, mode, name)
            result = run_bounded(full, env, TIME_LIMIT_SEC)
            assert_librsvg_is_product(stack, ctx)
            # SVG still enabled: a normal document must render, and a nested
            # document must return on its own. SVG removed: every document
            # must be rejected quickly.
            allow_error = (not ctx["svg"]) or name != "benign"
            expect_bounded(label, result, allow_error=allow_error)
            print(
                "ok %s exit=%s sec=%.2f rss=%s"
                % (label, result["exit"], result["elapsed"], result["rss_kb"])
            )


def main():
    depth = 12
    fanout = 10
    with tempfile.TemporaryDirectory(prefix="svg-limit-") as tmp:
        work = Path(tmp)
        docs = {
            "benign": work / "benign.svg",
            "use": work / "use.svg",
            "pattern": work / "pattern.svg",
        }
        docs["benign"].write_text(BENIGN_SVG)
        docs["use"].write_text(nested_use_svg(depth, fanout))
        docs["pattern"].write_text(nested_pattern_svg(depth, fanout))
        print(
            "documents: benign %d bytes, use %d bytes, pattern %d bytes"
            % (docs["benign"].stat().st_size, docs["use"].stat().st_size, docs["pattern"].stat().st_size)
        )
        try:
            check_stack("16", docs, work)
            check_stack("18", docs, work)
        except Failure as exc:
            print("FAIL: %s" % exc, file=sys.stderr)
            return 1
    print("all svg reference limits held")
    return 0


if __name__ == "__main__":
    sys.exit(main())
