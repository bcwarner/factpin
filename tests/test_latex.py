# SPDX-FileCopyrightText: 2026 Benjamin C. Warner
# SPDX-License-Identifier: MIT

"""Compile real documents and assert on what factpin.sty actually emitted.

Two tiers:

* The *stub* tests replace siunitx with a recorder (tests/latex/stub/siunitx.sty) that
  logs every call, so factpin.sty's group lookup, format dispatch and unit handling are
  verified on any TeX installation.
* The *siunitx* tests compile against the real package and are skipped when it is not
  installed (Debian/Ubuntu: ``apt install texlive-science``).
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import factpin

STUB_DIR = Path(__file__).parent / "latex" / "stub"

pytestmark = pytest.mark.skipif(
    shutil.which("pdflatex") is None, reason="pdflatex not installed"
)


def _has_siunitx() -> bool:
    kpsewhich = shutil.which("kpsewhich")
    if kpsewhich is None:
        return False
    return subprocess.run([kpsewhich, "siunitx.sty"], capture_output=True).returncode == 0


needs_siunitx = pytest.mark.skipif(
    not _has_siunitx(), reason="siunitx not installed (apt install texlive-science)"
)


def compile_tex(
    workdir: Path,
    body: str,
    *,
    stub: bool,
    halt: bool = True,
    overrides: "dict[str, str] | None" = None,
):
    """Run pdflatex on a document and return (returncode, log text).

    ``overrides`` maps a file name to replacement contents, written after factpin.sty
    and the stub are copied in -- e.g. to simulate an outdated package.
    """
    factpin.install_sty(workdir)
    if stub:
        shutil.copyfile(STUB_DIR / "siunitx.sty", workdir / "siunitx.sty")
    for name, text in (overrides or {}).items():
        (workdir / name).write_text(text, encoding="utf-8")

    (workdir / "doc.tex").write_text(
        "\\documentclass{article}\n"
        "\\usepackage{factpin}\n"
        "\\begin{document}\n"
        f"{body}\n"
        "\\end{document}\n",
        encoding="utf-8",
    )

    env = dict(os.environ)
    # Stop TeX wrapping \typeout and warning lines at 79 columns, which would otherwise
    # split the strings these tests grep for.
    env["max_print_line"] = "10000"
    env["error_line"] = "254"
    env["half_error_line"] = "238"
    # Search the working directory first so the stub siunitx wins over an installed one
    # no matter what TEXINPUTS the caller has set.
    env["TEXINPUTS"] = f"{workdir}:{os.environ.get('TEXINPUTS', '')}"

    cmd = ["pdflatex", "-interaction=nonstopmode"]
    if halt:
        cmd.append("-halt-on-error")
    cmd.append("doc.tex")

    proc = subprocess.run(cmd, cwd=workdir, capture_output=True, env=env)
    log = (workdir / "doc.log").read_text(encoding="utf-8", errors="replace")
    # l3msg wraps its own errors and warnings at ~78 columns and prefixes the
    # continuation lines with "(factpin)"; undo that so assertions can span a message.
    log = re.sub(r"\n\(factpin\)\s*", " ", log)
    return proc.returncode, log


def fixture_declarations(tmp_path: Path) -> str:
    """Generate declarations with the real Python API, so the two sides are tested together."""
    ctx = factpin.Context("results", path=tmp_path)
    ctx.add_group("auroc", places=3, format="ci")
    ctx.add_group("latency", unit=r"\milli\second", places=1)
    ctx.add_group("scores", places=2, format="list")
    ctx.add("auroc_a_mean", value=0.5, group="auroc")
    ctx.add("auroc_a_ci", values=[0.5017, 0.4523, 0.5488], group="auroc")
    ctx.add("train_time", value=12.34, group="latency")
    ctx.add("folds", values=[0.81, 0.79, 0.83], group="scores")
    ctx.add("n_patients", value=1234)
    ctx.add("never_used", value=99)
    ctx.write()
    return "\\input{results}"


def test_stub_dispatches_the_right_siunitx_call_per_group(tmp_path):
    body = (
        fixture_declarations(tmp_path) + "\n"
        "A \\cval{n_patients} B \\cval{auroc_a_mean} C \\cval{auroc_a_ci} "
        "D \\cval{train_time} E \\cval{folds}\n"
    )
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log

    calls = [line for line in log.splitlines() if line.startswith("FACTPIN|")]

    # No group -> plain \num, no options, no unit.
    assert "FACTPIN|num||1234|" in calls

    # Group with rounding, no unit -> \num carrying the group's options.
    assert "FACTPIN|num|round-mode=places,round-precision=3|0.5|" in calls

    # ci format -> point estimate as \num, interval as \numrange, same options.
    assert "FACTPIN|num|round-mode=places,round-precision=3|0.5017|" in calls
    assert (
        "FACTPIN|numrange|round-mode=places,round-precision=3|0.4523|0.5488|" in calls
    )

    # Group with a unit -> \qty, unit passed through verbatim.
    assert any(
        c.startswith("FACTPIN|qty|round-mode=places,round-precision=1|12.34|")
        and "milli" in c
        and "second" in c
        for c in calls
    ), calls

    # list format -> \numlist with siunitx's semicolon separator.
    assert "FACTPIN|numlist|round-mode=places,round-precision=2|0.81;0.79;0.83|" in calls


def test_stub_labels_each_constant_at_its_first_use(tmp_path):
    body = (
        fixture_declarations(tmp_path) + "\n"
        "First \\cval{auroc_a_mean} and again \\cval{auroc_a_mean}.\n"
    )
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log

    aux = (tmp_path / "doc.aux").read_text(encoding="utf-8")
    # Labelled exactly once despite two uses -- no duplicate-label warning.
    assert aux.count("\\newlabel{const:auroc_a_mean}") == 1
    assert "There were multiply-defined labels" not in log
    # A constant that is declared but never typeset gets no label.
    assert "\\newlabel{const:never_used}" not in aux


def test_stub_warns_about_declared_but_unused_constants_when_enabled(tmp_path):
    body = (
        "\\constsetup{warn-unused=true}\n"
        + fixture_declarations(tmp_path)
        + "\nOnly \\cval{n_patients} is used.\n"
    )
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    assert "never_used" in log
    assert "declared but never used" in log
    assert "never used with \\cval." in " ".join(log.split())
    # The one that *is* used must not be reported.
    assert "Constant 'n_patients' is declared but never used" not in log


def test_stub_unused_warning_is_off_by_default(tmp_path):
    # One warning per unused constant floods the log of a document that cites only part
    # of a shared results file, so the check is opt-in.
    body = fixture_declarations(tmp_path) + "\nOnly \\cval{n_patients} is used.\n"
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    assert "declared but never used" not in log


def test_stub_cvalraw_is_expandable_and_raw(tmp_path):
    body = (
        fixture_declarations(tmp_path) + "\n"
        "\\typeout{RAW1:\\cvalraw{auroc_a_mean}:}\n"
        "\\typeout{RAW2:\\cvalraw[2]{auroc_a_ci}:}\n"
        "\\edef\\x{\\cvalraw{train_time}}\\typeout{RAW3:\\x:}\n"
    )
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    assert "RAW1:0.5:" in log
    assert "RAW2:0.4523:" in log
    # Survives \edef, i.e. genuinely expandable -- usable in pgfplots coordinates.
    assert "RAW3:12.34:" in log


def test_stub_text_constant_is_typeset_verbatim(tmp_path):
    ctx = factpin.Context("results", path=tmp_path)
    ctx.add_text("best_model", r"Logistic regression (\textsc{l1})")
    ctx.add_text("best_task", "PHQ-9")
    ctx.write()
    body = (
        "\\input{results}\n"
        # \cval is protected (it labels and records use), so it cannot expand inside
        # \typeout. Typeset it into a box and compare against the literal text instead.
        "\\setbox0=\\hbox{\\cval{best_task}}\\setbox2=\\hbox{PHQ-9}\n"
        "\\typeout{TEXT1:\\ifdim\\wd0=\\wd2 same\\else differs\\fi:}\n"
        "Model: \\cval{best_model}.\n"
    )
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    # Text never reaches siunitx -- no \num, \qty or friends are called for it.
    assert not [line for line in log.splitlines() if line.startswith("FACTPIN|")]
    assert "TEXT1:same:" in log
    assert "declared but never used" not in log


def test_stub_text_constant_is_labelled_like_a_number(tmp_path):
    ctx = factpin.Context("results", path=tmp_path)
    ctx.add_text("best_model", "Logistic regression")
    ctx.write()
    body = "\\input{results}\nA \\cval{best_model} B \\cval{best_model}."
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    aux = (tmp_path / "doc.aux").read_text(encoding="utf-8")
    assert aux.count("\\newlabel{const:best_model}") == 1


def test_stub_unused_text_constant_is_warned_about(tmp_path):
    ctx = factpin.Context("results", path=tmp_path)
    ctx.add_text("stale_name", "Something nobody cites")
    ctx.add("n", value=1)
    ctx.write()
    body = "\\constsetup{warn-unused=true}\n\\input{results}\nOnly \\cval{n}."
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    assert "Constant 'stale_name' is declared but never used" in log


def test_stub_cvalraw_on_text_reports_it_has_no_number(tmp_path):
    # A text constant may contain commas; \cvalraw splits on commas, so handing back
    # a truncated fragment would be worse than refusing.
    ctx = factpin.Context("results", path=tmp_path)
    ctx.add_text("best_model", "Logistic regression, L1")
    ctx.write()
    body = "\\input{results}\nRaw: \\cvalraw{best_model}."
    rc, log = compile_tex(tmp_path, body, stub=True, halt=False)
    assert rc != 0
    # Expandable errors are truncated to one line, so only the leading words survive --
    # which is exactly why the message starts with them.
    assert "Text constant" in log


def test_stub_unknown_constant_is_a_hard_error(tmp_path):
    rc, log = compile_tex(
        tmp_path, "Value: \\cval{no_such_thing}.", stub=True, halt=False
    )
    assert rc != 0
    assert "Constant 'no_such_thing' is not defined" in log


def test_stub_arity_mismatch_is_a_hard_error(tmp_path):
    body = (
        "\\declconstgroup{g}{}{}{ci}\n"
        "\\declconst{bad}{0.5,0.4}{g}\n"
        "Value: \\cval{bad}.\n"
    )
    rc, log = compile_tex(tmp_path, body, stub=True, halt=False)
    assert rc != 0
    assert "expects 3" in log


def test_stub_undeclared_group_is_a_hard_error(tmp_path):
    body = "\\declconst{orphan}{0.5}{nogroup}\nValue: \\cval{orphan}.\n"
    rc, log = compile_tex(tmp_path, body, stub=True, halt=False)
    assert rc != 0
    assert "undeclared group 'nogroup'" in log


def test_stub_custom_format(tmp_path):
    body = (
        "\\defineconstformat[2]{over}{\\factpinnum{#1}/\\factpinnum{#2}}\n"
        "\\declconstgroup{g}{}{}{over}\n"
        "\\declconst{frac}{3,4}{g}\n"
        "Value: \\cval{frac}.\n"
    )
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    assert "FACTPIN|num||3|" in log
    assert "FACTPIN|num||4|" in log


def test_stub_ci_label_default_and_override(tmp_path):
    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext not available for text extraction")
    body = (
        "\\declconstgroup{g}{}{}{ci}\n"
        "\\declconst{x}{0.5,0.4,0.6}{g}\n"
        "A \\cval{x} B\n\n"
        "\\constsetup{ci-label={90\\% CI}}\n"
        "C \\cval{x} D\n"
    )
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    subprocess.run(
        ["pdftotext", "doc.pdf", "doc.txt"], cwd=tmp_path, check=True, capture_output=True
    )
    text = " ".join((tmp_path / "doc.txt").read_text(encoding="utf-8").split())
    # The stub typesets no numbers, so only factpin's own text is left in the PDF.
    assert "A (95% CI: ) B" in text
    # A custom label is used exactly as written; the colon is not added for it.
    assert "C (90% CI ) D" in text



def test_stub_old_siunitx_is_reported(tmp_path):
    stub = (STUB_DIR / "siunitx.sty").read_text(encoding="utf-8")
    old_stub = stub.replace("[2026/08/12 test stub]", "[2020/01/01 old test stub]")
    assert old_stub != stub
    rc, log = compile_tex(
        tmp_path, "Nothing here.", stub=True, overrides={"siunitx.sty": old_stub}
    )
    assert rc == 0, log
    flat = " ".join(log.split())
    assert "factpin needs siunitx v3 (2021/05/17) or later" in flat


def test_stub_current_siunitx_gives_no_siunitx_warning(tmp_path):
    rc, log = compile_tex(tmp_path, "Nothing here.", stub=True)
    assert rc == 0, log
    assert "needs siunitx v3" not in log



_UNIT_CI = (
    "\\declconstgroup{lat}{round-mode=places,round-precision=1}{\\milli\\second}{ci}\n"
    "\\declconst{lat}{12.34,12.01,12.66}{lat}\n"
)


def _calls(log):
    return [line for line in log.splitlines() if line.startswith("FACTPIN|")]


def test_stub_ci_units_all_puts_unit_on_range(tmp_path):
    body = "\\constsetup{ci-units=all}\n" + _UNIT_CI + "\\cval{lat}"
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    calls = _calls(log)
    assert any(c.startswith("FACTPIN|qty|") for c in calls), calls
    assert any(c.startswith("FACTPIN|qtyrange|") for c in calls), calls


def test_stub_ci_puts_unit_on_estimate_only_by_default(tmp_path):
    rc, log = compile_tex(tmp_path, _UNIT_CI + "\\cval{lat}", stub=True)
    assert rc == 0, log
    calls = _calls(log)
    assert any(c.startswith("FACTPIN|qty|") for c in calls), calls
    assert (
        "FACTPIN|numrange|round-mode=places,round-precision=1|12.01|12.66|" in calls
    ), calls
    assert not any(c.startswith("FACTPIN|qtyrange|") for c in calls), calls


def test_stub_bare_commands_apply_options_but_not_unit(tmp_path):
    body = (
        "\\defineconstformat[3]{bare}{\\factpinbarenum{#1} \\factpinbarerange{#2}{#3}}\n"
        "\\declconstgroup{g}{round-mode=places,round-precision=1}{\\milli\\second}{bare}\n"
        "\\declconst{x}{12.34,12.01,12.66}{g}\n"
        "\\cval{x}"
    )
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    calls = _calls(log)
    assert "FACTPIN|num|round-mode=places,round-precision=1|12.34|" in calls, calls
    assert (
        "FACTPIN|numrange|round-mode=places,round-precision=1|12.01|12.66|" in calls
    ), calls
    assert not any(c.startswith(("FACTPIN|qty|", "FACTPIN|qtyrange|")) for c in calls)


@needs_siunitx
def test_real_siunitx_compiles_and_rounds(tmp_path):
    body = (
        fixture_declarations(tmp_path) + "\n"
        "A \\cval{n_patients} B \\cval{auroc_a_ci} C \\cval{train_time} "
        "D \\cval{folds}\n"
    )
    rc, log = compile_tex(tmp_path, body, stub=False)
    assert rc == 0, log

    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext not available for text extraction")

    subprocess.run(
        ["pdftotext", "doc.pdf", "doc.txt"], cwd=tmp_path, check=True, capture_output=True
    )
    text = (tmp_path / "doc.txt").read_text(encoding="utf-8", errors="replace")
    text = text.replace("\u2212", "-").replace("\u2013", "-").replace("\u2009", " ")
    text = " ".join(text.split())

    assert "1234" in text
    assert "0.502" in text  # rounded to the group's 3 places
    # Note the space after the label: a control word eats a following space in the
    # format template, which silently glued these together at one point.
    assert "95% CI: 0.452" in text
    assert "0.549" in text
    assert "12.3 ms" in text  # rounded to 1 place, unit from the group


@needs_siunitx
def test_real_siunitx_example_project_compiles(tmp_path):
    examples = Path(__file__).resolve().parents[1] / "examples"
    if not (examples / "manuscript.tex").is_file():
        pytest.skip("examples/ not present (it is not tracked or shipped in the sdist)")
    for name in ("manuscript.tex", "analysis.py"):
        shutil.copyfile(examples / name, tmp_path / name)
    factpin.install_sty(tmp_path)

    ctx = factpin.Context("results", path=tmp_path)
    ctx.add_group("auroc", places=3, format="ci")
    ctx.add_group("latency", unit=r"\milli\second", places=1)
    ctx.add_group("pct", unit=r"\percent", places=1)
    ctx.add("auroc_a_mean", value=0.5017, group="auroc")
    ctx.add("auroc_a_ci", values=[0.5017, 0.4523, 0.5488], group="auroc")
    ctx.add("train_time", value=12.3456, group="latency")
    ctx.add("coverage", value=94.27, group="pct")
    ctx.add("n_patients", value=1234)
    ctx.add_text("best_model", r"logistic regression (\textsc{l1})")
    ctx.write()

    env = dict(os.environ)
    env["max_print_line"] = "10000"
    for _ in range(2):  # second pass resolves \pageref
        proc = subprocess.run(
            ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "manuscript.tex"],
            cwd=tmp_path,
            capture_output=True,
            env=env,
        )
    log = (tmp_path / "manuscript.log").read_text(encoding="utf-8", errors="replace")
    assert proc.returncode == 0, log
    assert "declared but never used" not in log


def test_stub_documentation_compiles(tmp_path):
    # Every example in the manual is typeset live with factpin itself, so a change to a
    # command or message that the manual relies on breaks this test.
    doc = Path(__file__).resolve().parents[1] / "ctan" / "factpin-doc.tex"
    if not doc.is_file():
        pytest.skip("ctan/factpin-doc.tex not present")
    # The manual is set in XCharter, which also loads the T2A (Cyrillic) encoding.
    # Debian splits both out of the base TeX Live packages.
    kpsewhich = shutil.which("kpsewhich")
    for needed, package in [
        ("XCharter.sty", "texlive-fonts-extra"),
        ("t2aenc.def", "texlive-lang-cyrillic"),
    ]:
        if kpsewhich is None or subprocess.run(
            [kpsewhich, needed], capture_output=True
        ).returncode != 0:
            pytest.skip(f"{needed} not installed (apt install {package})")
    factpin.install_sty(tmp_path)
    shutil.copyfile(STUB_DIR / "siunitx.sty", tmp_path / "siunitx.sty")
    shutil.copyfile(doc, tmp_path / doc.name)
    env = dict(os.environ)
    env["TEXINPUTS"] = f"{tmp_path}:{os.environ.get('TEXINPUTS', '')}"
    for _ in range(2):  # the second pass reads back every label \cval placed
        proc = subprocess.run(
            ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", doc.name],
            cwd=tmp_path,
            capture_output=True,
            env=env,
        )
    log = (tmp_path / "factpin-doc.log").read_text(encoding="utf-8", errors="replace")
    assert proc.returncode == 0, log
    assert "Constant '" not in log  # no factpin errors or warnings


@needs_siunitx
def test_l3build_regression_tests_pass(tmp_path):
    # The log-level tests in ctan/testfiles/, run by l3build against the real siunitx.
    # They run in a copy so the build directory never lands in the working tree.
    root = Path(__file__).resolve().parents[1]
    if shutil.which("l3build") is None:
        pytest.skip("l3build not installed")
    if not (root / "ctan" / "build.lua").is_file():
        pytest.skip("ctan/build.lua not present")
    shutil.copytree(root / "ctan" / "testfiles", tmp_path / "ctan" / "testfiles")
    shutil.copyfile(root / "ctan" / "build.lua", tmp_path / "ctan" / "build.lua")
    (tmp_path / "src" / "factpin" / "tex").mkdir(parents=True)
    factpin.install_sty(tmp_path / "src" / "factpin" / "tex")
    proc = subprocess.run(
        ["l3build", "check"], cwd=tmp_path / "ctan", capture_output=True, text=True
    )
    diffs = "\n".join(
        p.read_text(errors="replace")
        for p in (tmp_path / "ctan" / "build" / "test").glob("*.diff")
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr + diffs


# ---------------------------------------------------------------- format options

_PCI = (
    "\\defineconstoption{pci-sep}{;}\n"
    "\\defineconstoption[estimate,all]{pci-units}{estimate}\n"
    "\\defineconstformat[3]{pci}{(\\factpinnum{#1}\\constoption{pci-sep} "
    "\\ifconstoption{pci-units}{estimate}"
    "{\\factpinbarerange{#2}{#3}}{\\factpinrange{#2}{#3}})}\n"
    "\\declconstgroup{g}{}{\\milli\\second}{pci}\n"
    "\\declconst{x}{12.34,12.01,12.66}{g}\n"
)


def test_stub_user_option_text_value_is_readable_and_settable(tmp_path):
    body = (
        _PCI
        + "\\typeout{OPT1:\\constoption{pci-sep}:}\n"
        + "\\constsetup{pci-sep={,}}\n"
        + "\\typeout{OPT2:\\constoption{pci-sep}:}\n"
        + "\\begingroup\\constsetup{pci-sep={:}}\\typeout{OPT3:\\constoption{pci-sep}:}"
        + "\\endgroup\n"
        + "\\typeout{OPT4:\\constoption{pci-sep}:}\n"
    )
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    assert "OPT1:;:" in log  # default, and expandable inside \typeout
    assert "OPT2:,:" in log
    assert "OPT3:::" in log  # changed locally...
    assert "OPT4:,:" in log  # ...and restored after the group


def test_stub_user_choice_option_drives_the_format(tmp_path):
    rc, log = compile_tex(tmp_path, _PCI + "\\cval{x}", stub=True)
    assert rc == 0, log
    assert not any(c.startswith("FACTPIN|qtyrange|") for c in _calls(log))

    body = _PCI + "\\constsetup{pci-units=all}\n\\cval{x}"
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    assert any(c.startswith("FACTPIN|qtyrange|") for c in _calls(log))


def test_stub_user_choice_option_rejects_other_values(tmp_path):
    body = _PCI + "\\constsetup{pci-units=bogus}\n"
    rc, log = compile_tex(tmp_path, body, stub=True, halt=False)
    assert rc != 0
    assert "bogus" in log


def test_stub_user_option_default_must_be_a_valid_choice(tmp_path):
    body = "\\defineconstoption[a,b]{opt}{c}\n"
    rc, log = compile_tex(tmp_path, body, stub=True, halt=False)
    assert rc != 0


def test_stub_unknown_key_in_constsetup_is_still_an_error(tmp_path):
    rc, log = compile_tex(tmp_path, "\\constsetup{ci-lable={CI}}", stub=True, halt=False)
    assert rc != 0
    assert "ci-lable" in log


@pytest.mark.parametrize("key", ["ci-label", "ci-units", "warn-unused"])
def test_stub_existing_option_cannot_be_redefined(tmp_path, key):
    body = f"\\defineconstoption{{{key}}}{{x}}\n"
    rc, log = compile_tex(tmp_path, body, stub=True, halt=False)
    assert rc != 0
    assert f"Option '{key}' already exists" in log


def test_stub_undefined_option_is_an_error(tmp_path):
    rc, log = compile_tex(
        tmp_path, "\\typeout{\\constoption{nope}}", stub=True, halt=False
    )
    assert rc != 0
    assert "Option 'nope' is not defined" in log


def test_stub_builtin_options_are_readable_like_user_ones(tmp_path):
    body = "\\typeout{CIU:\\constoption{ci-units}:}\n"
    rc, log = compile_tex(tmp_path, body, stub=True)
    assert rc == 0, log
    assert "CIU:estimate:" in log
