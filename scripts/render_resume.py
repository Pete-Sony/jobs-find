#!/usr/bin/env python3
"""Render a tailored resume to PDF + Markdown for a given job_id.

Usage:
    python scripts/render_resume.py <job_id> [--no-validate]

Or as an import:
    from render_resume import render
    rc = render("acme-be-eng-7af")

Pipeline (per docs/PLAN.md §14.2):
    1. Resolve data/jobs/<job_id>/resume.json (exit 1 if missing).
    2. Write data/jobs/<job_id>/resume.md (markdown view).
    3. Invoke `typst compile` against profile/resume_templates/main.typ.
    4. ATS validation gate via `pdftotext` against jd.parsed.json must_have keywords.
    5. Section-order check on resume.md.
    6. Print "OK render_resume <job_id> <pdf_path>" on success.

Exit codes:
    0  success
    1  resume.json missing  (or other unrecoverable input error)
    2  ATS validation failed (must_have keywords missing)
    3  section order wrong in resume.md
    4  typst binary not on PATH
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

# Resolve repo root from this file's location: scripts/render_resume.py -> repo
REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_REL = Path("profile/resume_templates/main.typ")

SECTION_ORDER = ["Skills", "Experience", "Projects", "Education"]


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------

def _md_bullets(items):
    return "\n".join(f"- {b}" for b in items)


def render_markdown(data: dict) -> str:
    """Render resume.json -> markdown, in canonical §7 order.

    Section order: header, summary, skills, experience, projects, education.
    """
    lines: list[str] = []

    header = data.get("header") or {}
    name = header.get("name") or ""
    if name:
        lines.append(f"# {name}")
    contact_bits = []
    if header.get("email"):
        contact_bits.append(header["email"])
    if header.get("phone"):
        contact_bits.append(header["phone"])
    for link in header.get("links") or []:
        label = link.get("label") or "link"
        url = link.get("url") or ""
        contact_bits.append(f"{label}: {url}")
    if contact_bits:
        lines.append(" | ".join(contact_bits))

    summary = data.get("summary")
    if summary:
        lines.append("")
        lines.append("## Summary")
        lines.append(summary)

    skills = data.get("skills") or {}
    sk_lines = []
    for label, key in (
        ("Languages", "languages"),
        ("Frameworks", "frameworks"),
        ("Infrastructure", "infra"),
        ("Other", "other"),
    ):
        vals = skills.get(key) or []
        if vals:
            sk_lines.append(f"- **{label}:** {', '.join(vals)}")
    if sk_lines:
        lines.append("")
        lines.append("## Skills")
        lines.extend(sk_lines)

    experience = data.get("experience") or []
    if experience:
        lines.append("")
        lines.append("## Experience")
        for job in experience:
            company = job.get("company") or ""
            role = job.get("role") or ""
            loc = job.get("location") or ""
            start = job.get("start") or ""
            end = job.get("end") or ""
            head = f"### {role} — {company}"
            if loc:
                head += f" ({loc})"
            if start or end:
                head += f"  {start}–{end}"
            lines.append(head)
            bullets = job.get("bullets") or []
            if bullets:
                lines.append(_md_bullets(bullets))

    projects = data.get("projects") or []
    if projects:
        lines.append("")
        lines.append("## Projects")
        for p in projects:
            name = p.get("name") or ""
            stack = p.get("stack") or []
            head = f"### {name}"
            if stack:
                head += f" — {', '.join(stack)}"
            if p.get("fake"):
                head += " *[in progress]*"
            lines.append(head)
            bullets = p.get("bullets") or []
            if bullets:
                lines.append(_md_bullets(bullets))
            if p.get("fake") and p.get("fake_plan_path"):
                lines.append(f"> Build plan: {p['fake_plan_path']}")

    education = data.get("education") or []
    if education:
        lines.append("")
        lines.append("## Education")
        for e in education:
            school = e.get("school") or ""
            degree = e.get("degree") or ""
            year = e.get("year") or ""
            bits = [b for b in (degree, school, year) if b]
            lines.append(f"- {' — '.join(bits)}")

    lines.append("")  # trailing newline
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_render_error(job_dir: Path, message: str) -> None:
    err_path = job_dir / "render_error.md"
    err_path.write_text(
        f"# render_error\n\n{message}\n", encoding="utf-8"
    )


def _write_render_warning(job_dir: Path, message: str) -> None:
    warn_path = job_dir / "render_warning.md"
    warn_path.write_text(
        f"# render_warning\n\n{message}\n", encoding="utf-8"
    )


def _section_order_ok(md_text: str) -> bool:
    """Verify ## section headers appear in the documented order.

    We only enforce the order of the sections that exist; missing sections
    don't break the order, but reordering does.
    """
    seen: list[str] = []
    for line in md_text.splitlines():
        if line.startswith("## "):
            title = line[3:].strip()
            for canon in SECTION_ORDER:
                if title.lower() == canon.lower():
                    seen.append(canon)
                    break
    # seen must be a subsequence of SECTION_ORDER in the same order
    expected_iter = iter(SECTION_ORDER)
    for s in seen:
        for cand in expected_iter:
            if cand == s:
                break
        else:
            return False
    return True


# ---------------------------------------------------------------------------
# Main render function
# ---------------------------------------------------------------------------

def render(job_id: str, validate: bool = True) -> int:
    """Render resume for `job_id`. Returns process-style exit code."""
    job_dir = REPO_ROOT / "data" / "jobs" / job_id
    resume_json_path = job_dir / "resume.json"
    pdf_path = job_dir / "resume.pdf"
    md_path = job_dir / "resume.md"
    jd_parsed_path = job_dir / "jd.parsed.json"
    template_path = REPO_ROOT / TEMPLATE_REL

    # 1. Resume json must exist
    if not resume_json_path.is_file():
        msg = f"render_error: resume.json not found at {resume_json_path}"
        # Job dir might not exist; only write error file if it does
        if job_dir.is_dir():
            _write_render_error(job_dir, msg)
        print(msg, file=sys.stderr)
        return 1

    try:
        data = json.loads(resume_json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        _write_render_error(job_dir, f"render_error: resume.json invalid JSON: {exc}")
        print(f"render_error: invalid JSON in {resume_json_path}: {exc}", file=sys.stderr)
        return 1

    # 2. Markdown view
    md_text = render_markdown(data)
    md_path.write_text(md_text, encoding="utf-8")

    # 3. Typst compile
    if shutil.which("typst") is None:
        msg = (
            "render_error: typst binary not found on PATH. "
            "Install Typst (https://github.com/typst/typst) and re-run."
        )
        _write_render_error(job_dir, msg)
        print(msg, file=sys.stderr)
        return 4

    # Typst resolves string paths in `json()` against --root (default: template
    # dir). Pass --root=REPO_ROOT and a leading-slash project-relative path so
    # the template's `json(resume-path)` finds the file.
    rel_resume = "/" + str(resume_json_path.resolve().relative_to(REPO_ROOT))
    cmd = [
        "typst",
        "compile",
        f"--root={REPO_ROOT}",
        f"--input=resume={rel_resume}",
        str(template_path),
        str(pdf_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
        )
    except OSError as exc:
        _write_render_error(job_dir, f"render_error: failed to invoke typst: {exc}")
        print(f"render_error: failed to invoke typst: {exc}", file=sys.stderr)
        return 4

    if proc.returncode != 0:
        _write_render_error(
            job_dir,
            "render_error: typst compile failed.\n\n"
            f"## stderr\n```\n{proc.stderr}\n```\n\n"
            f"## stdout\n```\n{proc.stdout}\n```\n",
        )
        print(f"render_error: typst compile failed (rc={proc.returncode})", file=sys.stderr)
        if proc.stderr:
            print(proc.stderr, file=sys.stderr)
        return 1

    # 5. Section order check (do this on the markdown we already wrote)
    # (numbered out of order vs spec, but cheap and orthogonal to validation)
    if not _section_order_ok(md_text):
        _write_render_error(
            job_dir,
            "render_error: resume.md section order does not match "
            f"required order {SECTION_ORDER}.",
        )
        # Also delete the PDF so a malformed artifact isn't picked up.
        try:
            pdf_path.unlink()
        except OSError:
            pass
        print("render_error: section order incorrect in resume.md", file=sys.stderr)
        return 3

    # 4. ATS validation gate
    if validate and jd_parsed_path.is_file():
        try:
            jd = json.loads(jd_parsed_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            jd = {}
        must_have = jd.get("must_have") or []

        if must_have:
            if shutil.which("pdftotext") is None:
                # Soft pass per spec: warn, do not fail.
                msg = (
                    "render_warning: pdftotext not on PATH; ATS keyword "
                    "validation skipped. Install poppler-utils to enable."
                )
                _write_render_warning(job_dir, msg)
                print(msg, file=sys.stderr)
            else:
                try:
                    pdf_proc = subprocess.run(
                        ["pdftotext", str(pdf_path), "-"],
                        capture_output=True,
                        text=True,
                    )
                except OSError as exc:
                    msg = f"render_warning: pdftotext invocation failed: {exc}"
                    _write_render_warning(job_dir, msg)
                    print(msg, file=sys.stderr)
                else:
                    if pdf_proc.returncode != 0:
                        msg = (
                            "render_warning: pdftotext exited non-zero "
                            f"(rc={pdf_proc.returncode}); ATS check skipped.\n"
                            f"stderr:\n{pdf_proc.stderr}"
                        )
                        _write_render_warning(job_dir, msg)
                        print(msg, file=sys.stderr)
                    else:
                        haystack = pdf_proc.stdout.lower()
                        missing = [
                            kw for kw in must_have
                            if str(kw).lower() not in haystack
                        ]
                        if missing:
                            _write_render_error(
                                job_dir,
                                "render_error: ATS validation failed. "
                                "Resume PDF is missing required keywords:\n"
                                + "\n".join(f"- {m}" for m in missing),
                            )
                            try:
                                pdf_path.unlink()
                            except OSError:
                                pass
                            print(
                                "render_error: missing must_have keywords: "
                                + ", ".join(missing),
                                file=sys.stderr,
                            )
                            return 2

    # Success
    # Clean up any stale render_error.md from a prior failed run.
    err_path = job_dir / "render_error.md"
    if err_path.exists():
        try:
            err_path.unlink()
        except OSError:
            pass

    print(f"OK render_resume {job_id} {pdf_path}")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="render_resume",
        description="Render a tailored resume to PDF + Markdown.",
    )
    p.add_argument("job_id", help="Job id (directory under data/jobs/)")
    p.add_argument(
        "--no-validate",
        action="store_true",
        help="Skip the ATS keyword validation gate (used by tests).",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    return render(args.job_id, validate=not args.no_validate)


if __name__ == "__main__":
    sys.exit(main())
