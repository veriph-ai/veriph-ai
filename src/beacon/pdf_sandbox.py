"""Run poppler on an untrusted PDF with a timeout, resource limits and a macOS sandbox.

Ported from an unpublished research tree's pdf_sandbox.py, for document
intake. The controls are unchanged.
What changed in the port:
  - the poppler bin dir is read when a tool is first needed, not at import, so importing
    beacon never fails on a machine without poppler;
  - there is NO default bin dir. Intake runs a pinned converter, so an unset
    BEACON_POPPLER_BIN is an instrument error, never a silent fall back to whatever is on PATH;
  - Pillow is imported only where pixels are read (open_gray);
  - pdfinfo's raw output is exposed (pdfinfo_text) so intake can read the Encrypted line
    under the same 1..N / exactly-once rules as the page lines.

Every failure raises InstrumentError. A caller reports that file as refused or not checked,
never as clean.

  process   one poppler binary per call, exec'd as a separate program (no linking, no bindings).
  sandbox   sandbox-exec: no network; writes only inside the call's own temp dir and /dev/null;
            exec only the named binary; NO READS under /Volumes, /Users, /private/tmp,
            /private/var/tmp or the home folder (HOME as set, and the account's home from the
            user database, wherever they are). The input is read as a COPY in the call's own
            temp dir (stage()), and run() refuses a work dir under any denied root. Reads elsewhere (/opt, /System,
            /private, /etc) are NOT restricted: dylibs, fonts and the tools live there.
  limits    wall-clock timeout (process group killed), RLIMIT_CPU, RLIMIT_FSIZE, RLIMIT_NOFILE.
            Memory is NOT capped: macOS does not enforce RLIMIT_AS. The pixel budget is the bound.
  output    the tool writes to a file inside the temp dir, never to a pipe, so RLIMIT_FSIZE caps it.
            The parent reads it unsandboxed, so it reads only a regular file with one link and no
            link in its path (read_output): the tool can make a symbolic link in its own folder to a
            file it is denied, and the parent would follow it.
  env       the tool gets a fixed environment (PATH, HOME and TMPDIR, both the work dir), never the
            parent's, which can hold API tokens.
  pixels    page sizes are read (sandboxed pdfinfo) BEFORE any render; a page over MAX_PAGE_PX or a
            document over MAX_DOC_PX at the render dpi is refused. Pillow's bomb limit is set to the
            same page bound and its warning is an error.
  xml       output holding "<!ENTITY" is refused before parsing; expat >= 2.4 also limits expansion.

Measured on macOS only. A Linux deployment needs its own sandbox (container with no network,
read-only root, memory and pid limits); this module refuses to run off macOS.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import warnings
import xml.etree.ElementTree as ET

TIMEOUT_S = 120          # wall clock per call
CPU_S = 120              # RLIMIT_CPU per call
FSIZE_B = 268_435_456    # RLIMIT_FSIZE: largest single file a call may write (256 MiB)
NOFILE = 256
MAX_PAGE_PX = 40_000_000     # about 26 x 26 in at 150 dpi; letter at 150 dpi is 2.1 M
MAX_DOC_PX = 2_000_000_000   # summed over pages
MAX_PAGES = 5_000
# Session scratch and blind-reader dirs live under /private/tmp and /private/var/tmp.
#: The fixed roots. denied_read_roots() adds the home folders, which differ per account.
DENIED_READ_ROOTS = ("/Volumes", "/Users", "/private/tmp", "/private/var/tmp")
#: Stand-ins for the two home folders in profile_template_sha256, so the hash is the same on
#: every machine.
HOME_PLACEHOLDERS = ("<HOME>", "<ACCOUNT_HOME>")
POPPLER_ENV = "BEACON_POPPLER_BIN"
#: pdffonts and pdfimages added for the text-layer check: both ship in the pinned
#: build and read only the staged copy.
TOOLS = ("pdftotext", "pdftoppm", "pdftohtml", "pdfinfo", "pdffonts", "pdfimages")
#: qpdf, for the text-layer check's hidden-text test. A separate binary under the
#: same sandbox and limits. PINNED:
#: any other version is an instrument error, so the check reads NOT CHECKED rather than running an
#: unreviewed parser. 12.3.2: released 2026-01-24 (GitHub release page; installed here 2026-02-08), so
#: older than the 14-day age gate; license Apache-2.0 (its LICENSE.txt), checked before it was added.
QPDF_ENV = "BEACON_QPDF_BIN"
PINNED_QPDF_VERSION = "12.3.2"
QPDF_STDOUT_CAP = 64 << 20   # stdout bytes read from one qpdf call; a longer output fails the call


class InstrumentError(RuntimeError):
    pass


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root + "/")


def homes() -> tuple[str, str]:
    """The two home folders the sandbox denies, resolved: HOME as set, and the account's home
    from the user database. A home under /Users is already denied; a home elsewhere (a network
    home, a service account, a HOME pointed somewhere else) is not, so both are named.

    An unset or relative HOME is replaced by the account's home, and the reverse. No home at all,
    or a home that is the root folder, is an InstrumentError: there is nothing to deny, or
    denying it would deny every read."""
    try:
        import pwd  # POSIX only; this runs only after the callers' macOS check
        account = pwd.getpwuid(os.getuid()).pw_dir
    except (ImportError, KeyError):
        account = ""
    env = os.environ.get("HOME", "")
    found = [os.path.realpath(h) if h and os.path.isabs(h) else "" for h in (env, account)]
    found = [h or found[0] or found[1] for h in found]
    if not found[0]:
        raise InstrumentError("no home folder: HOME is unset or relative and the account has none")
    for h in found:
        if h == "/":
            raise InstrumentError("the home folder is /; the sandbox cannot deny it")
    return found[0], found[1]


def denied_read_roots() -> tuple[str, ...]:
    """The fixed roots plus the home folders. Off macOS, only the fixed roots: the sandbox
    refuses to run there, and the home lookup needs the POSIX user database."""
    if sys.platform != "darwin":
        return DENIED_READ_ROOTS
    return DENIED_READ_ROOTS + homes()


def poppler_bin() -> str:
    """The configured poppler bin dir. Unset, missing or under a denied root is an error."""
    raw = os.environ.get(POPPLER_ENV)
    if not raw:
        raise InstrumentError(f"{POPPLER_ENV} is not set; intake runs only a configured, pinned poppler")
    real = os.path.realpath(raw)
    if any(_under(real, r) for r in denied_read_roots()):
        raise InstrumentError(f"{POPPLER_ENV}={raw} is under a denied read root")
    if not os.path.isdir(real):
        raise InstrumentError(f"{POPPLER_ENV}={raw} is not a directory")
    return real


def tool(name: str) -> str:
    """Absolute, resolved path of one poppler tool in the configured bin dir."""
    if name not in TOOLS:
        raise InstrumentError(f"not a poppler tool this module runs: {name}")
    path = os.path.realpath(os.path.join(poppler_bin(), name))
    if not (os.path.isfile(path) and os.access(path, os.X_OK)):
        raise InstrumentError(f"{name} not found or not executable in {POPPLER_ENV}")
    return path


def poppler_version() -> str:
    """The version line of the configured pdftotext (unsandboxed: -v reads no input)."""
    p = subprocess.run([tool("pdftotext"), "-v"], capture_output=True, text=True, timeout=30)
    lines = (p.stderr or p.stdout).splitlines()
    if not lines:
        raise InstrumentError("pdftotext -v printed nothing")
    return lines[0].strip()


def qpdf_tool() -> str:
    """The configured qpdf binary, at the pinned version. Unset, missing, under a denied root or any
    other version is an InstrumentError."""
    raw = os.environ.get(QPDF_ENV)
    if not raw:
        raise InstrumentError(f"{QPDF_ENV} is not set; the text-layer check runs only a configured, pinned qpdf")
    real = os.path.realpath(raw)
    if any(_under(real, r) for r in denied_read_roots()):
        raise InstrumentError(f"{QPDF_ENV}={raw} is under a denied read root")
    if not (os.path.isfile(real) and os.access(real, os.X_OK)):
        raise InstrumentError(f"{QPDF_ENV}={raw} is not an executable file")
    try:  # unsandboxed: --version reads no input
        p = subprocess.run([real, "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise InstrumentError(f"qpdf --version failed: {type(e).__name__}") from None
    first = (p.stdout or "").splitlines()[:1]
    if p.returncode != 0 or first != [f"qpdf version {PINNED_QPDF_VERSION}"]:
        raise InstrumentError(f"qpdf is not the pinned {PINNED_QPDF_VERSION}: {first[0][:60] if first else 'no version line'}")
    return real


def qpdf_stdout(args, pdf, workdir, **kw) -> bytes:
    """qpdf's stdout on the staged copy, sandboxed, read up to QPDF_STDOUT_CAP. qpdf's exit 3 (it
    recovered from damage and warned) is made 0 by --warning-exit-0, as poppler recovers silently;
    any other failure raises."""
    return _sandboxed_stdout(qpdf_tool(), "qpdf", ["--warning-exit-0", *args], pdf, workdir,
                             cap=kw.pop("cap", QPDF_STDOUT_CAP), **kw)


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def profile(workdir: str, exe: str, home_dirs=None) -> str:
    """The sandbox-exec profile for one call. Public so intake can record its hash.
    `home_dirs` is the pair from homes(), read now when not given; both are always written,
    even when one repeats the other or sits under /Users, so the profile has one shape."""
    home_dirs = homes() if home_dirs is None else home_dirs
    return ("(version 1)(allow default)(deny network*)"
            "(deny file-write*)"
            f"(allow file-write* (subpath {_q(workdir)}) (literal \"/dev/null\") (literal \"/dev/dtracehelper\"))"
            "(deny file-read* (subpath \"/Volumes\") (subpath \"/Users\")"
            " (subpath \"/private/tmp\") (subpath \"/private/var/tmp\")"
            f" (subpath {_q(home_dirs[0])}) (subpath {_q(home_dirs[1])}))"
            "(deny process-exec)"
            f"(allow process-exec (literal {_q(exe)}))")


def profile_template_sha256() -> str:
    """Hash of the profile with fixed placeholders, so it is the same on every run and machine."""
    return hashlib.sha256(profile("<WORKDIR>", "<EXE>", HOME_PLACEHOLDERS).encode()).hexdigest()


def _limits(cpu_s, fsize_b):
    # `resource` is POSIX only. It is imported here, which runs only after `run` and
    # `_sandboxed_stdout` have refused every platform but macOS, so importing this
    # module works on Windows.
    import resource

    def f():
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        resource.setrlimit(resource.RLIMIT_FSIZE, (fsize_b, fsize_b))
        resource.setrlimit(resource.RLIMIT_NOFILE, (NOFILE, NOFILE))
    return f


def _child_env(workdir: str) -> dict:
    """The tool's whole environment. The parent's can hold a CourtListener or model token, and the
    sandbox does not hide it; poppler and qpdf need none of it."""
    return {"PATH": "/usr/bin:/bin", "HOME": workdir, "TMPDIR": workdir}


def _check_workdir(workdir, roots):
    for root in roots:
        if _under(workdir, root):
            raise InstrumentError(f"work dir {workdir} is under {root}, which the sandbox cannot read")


def run(exe, args, workdir, *, timeout=None, cpu_s=None, fsize_b=None, sandbox=True):
    """Run exe (absolute path) with args inside workdir. Returns the process; raises InstrumentError.
    Unset limits take the module values at call time, so a caller (or a test) can lower them."""
    timeout = TIMEOUT_S if timeout is None else timeout
    cpu_s = CPU_S if cpu_s is None else cpu_s
    fsize_b = FSIZE_B if fsize_b is None else fsize_b
    if sys.platform != "darwin":
        raise InstrumentError("pdf_sandbox is measured on macOS only")
    exe = os.path.realpath(exe)
    workdir = os.path.realpath(workdir)
    home_dirs = homes()
    _check_workdir(workdir, DENIED_READ_ROOTS + home_dirs)
    cmd = [exe, *args]
    if sandbox:
        cmd = ["/usr/bin/sandbox-exec", "-p", profile(workdir, exe, home_dirs), *cmd]
    p = subprocess.Popen(cmd, cwd=workdir, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.PIPE, start_new_session=True, env=_child_env(workdir),
                         preexec_fn=_limits(cpu_s, fsize_b))
    try:
        _, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        raise InstrumentError(f"timeout after {timeout}s: {os.path.basename(exe)}")
    if p.returncode != 0:
        why = {-signal.SIGXCPU: "cpu limit", -signal.SIGXFSZ: "file-size limit",
               -signal.SIGKILL: "killed"}.get(p.returncode, f"exit {p.returncode}")
        raise InstrumentError(f"{os.path.basename(exe)}: {why}: {err[-300:].decode('latin-1', 'replace')}")
    return p


def stage(pdf, workdir):
    """Copy the input into the work dir (outside the sandbox) and return the copy's path.
    The sandboxed tool may read only this copy among files under /Volumes or /Users."""
    workdir = os.path.realpath(workdir)
    dst = os.path.join(workdir, "input.pdf")
    if os.path.realpath(pdf) != dst:
        shutil.copyfile(pdf, dst)
    return dst


def output_path(workdir, rel) -> str:
    """The resolved path of a file a sandboxed tool wrote at `rel` in `workdir`, after checks.

    The tool may write anything in its work folder, including a symbolic link to a file it is
    denied, and the parent's reads are not sandboxed. So the path must have no link in any part
    and name a regular file with one link; anything else raises InstrumentError."""
    base = os.path.realpath(workdir)
    path = os.path.join(base, rel)
    if not os.path.lexists(path):
        raise InstrumentError("no output file")
    if os.path.realpath(path) != path:
        raise InstrumentError("tool output is a link or is under one; refused")
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise InstrumentError("tool output is not a regular file with one link; refused")
    return path


def read_output(workdir, rel) -> bytes:
    """The bytes of a file a sandboxed tool wrote, read only after output_path's checks, and
    opened without following a link."""
    path = output_path(workdir, rel)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        raise InstrumentError("tool output could not be opened without following a link") from None
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise InstrumentError("tool output is not a regular file with one link; refused")
        return fh.read()


def tool_output(name, args, pdf, out_name, workdir, **kw):
    """Run a poppler tool that writes out_name inside workdir; return its bytes (size-capped by FSIZE)."""
    run(tool(name), [*args, stage(pdf, workdir), out_name], workdir, **kw)
    if not os.path.lexists(os.path.join(workdir, out_name)):
        raise InstrumentError(f"{name}: no output file")
    return read_output(workdir, out_name)


def parse_xml(data):
    if b"<!ENTITY" in data:
        raise InstrumentError("tool output declares an XML entity; refused")
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise InstrumentError(f"tool output is not well-formed XML: {e}")


_SIZE = re.compile(rb"^Page\s+(\d+) size:\s+([\d.]+) x ([\d.]+) pts", re.M)
_ROT = re.compile(rb"^Page\s+(\d+) rot:\s+(-?\d+)", re.M)
_ENCRYPTED = re.compile(rb"^Encrypted:\s+(\S+)", re.M)


def tool_stdout(name, args, pdf, workdir, **kw) -> bytes:
    """A poppler tool's stdout, sandboxed, for tools with no output-file flag.

    The exec allowlist names one binary, so no shell redirect. Stdout is read from a pipe capped at
    1 MiB; a longer output breaks the pipe and fails, so the cap stands in for RLIMIT_FSIZE."""
    return _sandboxed_stdout(tool(name), name, args, pdf, workdir, cap=1 << 20, **kw)


def _sandboxed_stdout(exe, name, args, pdf, workdir, *, cap, **kw) -> bytes:
    workdir = os.path.realpath(workdir)
    if sys.platform != "darwin":
        raise InstrumentError("pdf_sandbox is measured on macOS only")
    home_dirs = homes()
    _check_workdir(workdir, DENIED_READ_ROOTS + home_dirs)
    cmd = ["/usr/bin/sandbox-exec", "-p", profile(workdir, exe, home_dirs), exe, *args, stage(pdf, workdir)]
    p = subprocess.Popen(cmd, cwd=workdir, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, start_new_session=True, env=_child_env(workdir),
                         preexec_fn=_limits(kw.get("cpu_s", CPU_S), kw.get("fsize_b", FSIZE_B)))
    # The pipe is read in a thread, so the timeout also covers a tool that keeps its output open
    # and never writes: a read in this thread would block past it, and a sleeping tool uses no
    # CPU, so RLIMIT_CPU would not end it either.
    timeout = kw.get("timeout", TIMEOUT_S)
    deadline = time.monotonic() + timeout
    got: dict = {}

    def _read():
        try:
            got["out"] = p.stdout.read(cap)
            got["extra"] = p.stdout.read(1)
        except (OSError, ValueError):
            got["out"], got["extra"] = b"", b""
    reader = threading.Thread(target=_read, daemon=True)
    reader.start()
    try:
        reader.join(timeout)
        if reader.is_alive():
            raise subprocess.TimeoutExpired(cmd, timeout)
        p.stdout.close()
        p.wait(timeout=max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        reader.join(5)
        raise InstrumentError(f"timeout: {name}")
    out, extra = got["out"], got["extra"]
    if extra:
        raise InstrumentError(f"{name}: output over the {cap}-byte cap")
    if p.returncode != 0:
        raise InstrumentError(f"{name}: exit {p.returncode}")
    return out


def pdfinfo_text(pdf, workdir, **kw) -> bytes:
    """pdfinfo's stdout for every page, sandboxed (pdfinfo output for MAX_PAGES pages is well
    under tool_stdout's 1 MiB cap)."""
    return tool_stdout("pdfinfo", ["-f", "1", "-l", str(MAX_PAGES + 1)], pdf, workdir, **kw)


def geometry_from_info(out: bytes):
    """[(w_pt, h_pt, rot)] for every page, from pdfinfo_text output."""
    found = _SIZE.findall(out)
    if not found:
        raise InstrumentError("pdfinfo: no page sizes")
    # pdfinfo before 26.07 does not sanitize metadata, so a title can forge a "Page N size:" line
    # (measured on 26.02.0). Page numbers must run 1..N, each exactly once, or the file is refused.
    if [int(n) for n, _, _ in found] != list(range(1, len(found) + 1)):
        raise InstrumentError("pdfinfo: page lines are not 1..N exactly once (forged metadata?)")
    rots = _ROT.findall(out)
    if [int(n) for n, _ in rots] != list(range(1, len(found) + 1)):
        raise InstrumentError("pdfinfo: rot lines are not 1..N exactly once (forged metadata?)")
    if len(found) > MAX_PAGES:
        raise InstrumentError(f"more than {MAX_PAGES} pages")
    return [(float(w), float(h), int(r) % 360) for (_, w, h), (_, r) in zip(found, rots)]


def encrypted_from_info(out: bytes) -> bool:
    """True when pdfinfo reports encryption. Exactly one Encrypted line, or the file is refused."""
    found = _ENCRYPTED.findall(out)
    if len(found) != 1:
        raise InstrumentError("pdfinfo: Encrypted line is not present exactly once (forged metadata?)")
    if found[0] not in (b"yes", b"no"):
        raise InstrumentError("pdfinfo: Encrypted line is neither yes nor no")
    return found[0] == b"yes"


def page_geometry(pdf, workdir, **kw):
    return geometry_from_info(pdfinfo_text(pdf, workdir, **kw))


def page_sizes(pdf, workdir, **kw):
    return [(w, h) for w, h, _ in page_geometry(pdf, workdir, **kw)]


def check_pixel_budget(sizes, dpi):
    k = (dpi / 72.0) ** 2
    total = 0
    for i, (w, h) in enumerate(sizes, 1):
        px = w * h * k
        if px > MAX_PAGE_PX:
            raise InstrumentError(f"page {i}: {w:.0f}x{h:.0f} pt is {px / 1e6:.0f} M px at {dpi} dpi; over the page budget")
        total += px
    if total > MAX_DOC_PX:
        raise InstrumentError(f"document is {total / 1e6:.0f} M px at {dpi} dpi; over the document budget")


def open_gray(path):
    """`path` is a file path or a binary file object; a tool's render is passed as the bytes
    read_output gave, so the parent never follows a link the tool made."""
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_PAGE_PX
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            return Image.open(path).convert("L")
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as e:
            raise InstrumentError(f"render over the pixel bound: {e}")


def _user_temp_dir() -> str:
    """macOS's per-user temp folder (`getconf DARWIN_USER_TEMP_DIR`), resolved, or "" when the
    command fails, prints nothing, or names no existing folder."""
    try:
        out = subprocess.run(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    real = os.path.realpath(out) if out and os.path.isabs(out) else ""
    return real if real and os.path.isdir(real) else ""


def work_parent():
    """The folder a call's work folder is made in, or None for the default temp folder.

    The temp folder (TMPDIR) when the sandbox can read it; otherwise macOS's per-user temp folder
    when the sandbox can read that. When neither can be read, None: the work folder is made in
    the temp folder and run() refuses it, as before. Off macOS, always None.
    """
    if sys.platform != "darwin":
        return None
    try:
        roots = denied_read_roots()
    except InstrumentError:
        return None  # run() raises the same error
    for place in (os.path.realpath(tempfile.gettempdir()), _user_temp_dir()):
        if place and not any(_under(place, r) for r in roots):
            return place
    return None


def workdir():
    """A private work folder for one call, removed after it; made in work_parent()."""
    return tempfile.TemporaryDirectory(prefix="pdfsbx-", dir=work_parent())
