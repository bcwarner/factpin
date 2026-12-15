-- SPDX-FileCopyrightText: 2026 Benjamin C. Warner
-- SPDX-License-Identifier: MIT

-- l3build configuration for the CTAN release of factpin.sty.
--
-- Run everything from this directory:
--   l3build check                 regression tests in testfiles/
--   l3build save <name>           regenerate testfiles/<name>.tlg after a deliberate change
--   l3build ctan                  tests, then the manual, then factpin-ctan.zip
--   l3build upload --dry-run      send the zip to CTAN's validator; submits nothing
--   l3build upload                validate, then ask before submitting for real
--
-- The Python tests (pytest, at the repository root) remain the main test suite; these
-- cover the LaTeX interface at the level of the log.

module = "factpin"

-- The single source of truth for the .sty is the copy shipped inside the Python package,
-- so PyPI and CTAN always release the same file.
sourcefiledir = "../src/factpin/tex"
sourcefiles   = {"factpin.sty"}
installfiles  = {"factpin.sty"}
unpackfiles   = {}

typesetfiles = {"factpin-doc.tex"}
-- README.md here is the CTAN one (the repository's is for PyPI); LICENSE is shared.
docfiles     = {"README.md"}
textfiles    = {"LICENSE"}
textfiledir  = ".."

checkengines = {"pdftex"}
checkruns    = 1

-- Builds land in ./build; the zip is factpin-ctan.zip next to this file, with a
-- ready-to-install TDS tree (factpin.tds.zip) inside it.
packtdszip = true

-- Version and date come from the .sty itself, so nothing here goes stale.
local function sty_provides()
  local f = assert(io.open(sourcefiledir .. "/factpin.sty", "r"))
  local text = f:read("*a")
  f:close()
  local date, version =
    text:match("\\ProvidesExplPackage%s*{factpin}%s*{([^}]+)}%s*{([^}]+)}")
  return assert(date, "no \\ProvidesExplPackage line in factpin.sty"), version
end
local sty_date, sty_version = sty_provides()

uploadconfig = {
  pkg         = "factpin",
  version     = sty_version .. " " .. sty_date,
  author      = "Benjamin C. Warner",
  uploader    = "Benjamin C. Warner",
  -- email is left out on purpose: l3build asks for it, or pass --email.
  license     = "mit",
  ctanPath    = "/macros/latex/contrib/factpin",
  summary     = "Pin constants computed in analysis code into a LaTeX manuscript",
  description = [[
<p>factpin lets a manuscript refer to numbers computed by analysis code the way it
refers to citations and labels. A companion Python package (factpin, on PyPI) writes
a file of named constants together with their rounding, units and layout; in the
document, <code>\cval{name}</code> typesets one through siunitx.</p>
<p>A misspelled or missing constant is a hard error, every constant gets a label at
the point where the reader first meets it, and constants that are declared but never
used can be reported. Layouts such as confidence intervals and ranges are built in,
and new ones, with their own key–value options, can be defined in the preamble.</p>
<p>The package needs only siunitx (version 3) and the LaTeX kernel.</p>
]],
  topic       = {"data-import", "numbers", "scientific-docs", "label-ref"},
  home        = "https://github.com/bcwarner/factpin",
  repository  = "https://github.com/bcwarner/factpin",
  bugtracker  = "https://github.com/bcwarner/factpin/issues",
  update      = false, -- first upload; set to true afterwards
  announcement_file = "announcement.txt",
  note_file         = "note.txt",
}
