#!/usr/bin/env bash
# Check whether this repository is ready to be published on GitHub.
#
# The script only reads. It prints PASS, WARN and FAIL lines, and exits with 1
# if there is a FAIL. It looks at the files that `git add -A` would include:
# tracked files plus untracked files that are not ignored.
#
#   bash scripts/prepare-public-repo.sh
#
# Machine names are not stored here. The script takes them from `hostname` and
# ~/.ssh/config. Add more with PRIVATE_NAMES="name1 name2".
# FAIL lines name the file and line of a possible secret, but never print it.
set -uo pipefail
export GIT_OPTIONAL_LOCKS=0 LC_ALL=C
cd "$(dirname "$0")/.." || exit 2
git rev-parse --git-dir >/dev/null || exit 2

passes=0 warns=0 fails=0
pass() { printf 'PASS  %s\n' "$1"; passes=$((passes + 1)); }
warn() { printf 'WARN  %s\n' "$1"; warns=$((warns + 1)); }
fail() { printf 'FAIL  %s\n' "$1"; fails=$((fails + 1)); }
section() { printf '\n== %s ==\n' "$1"; }
# Print at most 12 lines of $1, indented.
detail() {
    local total
    total=$(printf '%s\n' "$1" | wc -l)
    printf '%s\n' "$1" | head -n 12 | cut -c1-170 | sed 's/^/        /'
    if ((total > 12)); then printf '        ... and %d more\n' $((total - 12)); fi
}
files() {
    local f
    git ls-files -z --cached --others --exclude-standard | sort -zu |
        while IFS= read -r -d '' f; do
            if [[ -f $f && ! -L $f ]]; then printf '%s\0' "$f"; fi
        done
}
# Text files only. Prints file:line:text.
search() { files | xargs -0 -r grep -nIHE "$@" -- ; }
# report LEVEL TITLE HITS: LEVEL if there are hits, PASS otherwise.
report() {
    if [[ -n $3 ]]; then
        "$1" "$2: $(printf '%s\n' "$3" | wc -l) found"
        detail "$3"
    else
        pass "$2: none"
    fi
}

section 'Required files'
if [[ ! -f LICENSE ]]; then
    fail 'LICENSE is missing'
elif head -n 3 LICENSE | grep -q 'Mozilla Public License Version 2.0'; then
    pass 'LICENSE is MPL-2.0'
else
    fail 'LICENSE is not the MPL-2.0 text'
fi
for path in README.md assets/logo conformance-vectors conformance-vectors/LICENSE \
    paper/build/main.pdf scoreboard/scoreboard-data.json dist/SHA256SUMS scripts/verify-release.sh; do
    if [[ -d $path && -n $(ls -A "$path") ]] || [[ -s $path ]]; then
        pass "$path exists"
    else
        fail "$path is missing or empty"
    fi
done
if [[ -f README.md ]]; then
    if grep -qE '(^|[^A-Za-z])MPL([^A-Za-z]|$)|Mozilla Public License' README.md; then
        pass 'README.md names the licence'
    else
        warn 'README.md does not name the licence'
    fi
fi
if [[ -f scoreboard/scoreboard-data.json ]]; then
    if python3 -I -c 'import json, sys; json.load(open(sys.argv[1]))' scoreboard/scoreboard-data.json 2>/dev/null; then
        pass 'scoreboard-data.json is valid JSON'
    else
        fail 'scoreboard-data.json is not valid JSON'
    fi
fi
if [[ -f paper/build/main.pdf ]]; then
    if git check-ignore -q paper/build/main.pdf; then
        warn 'paper/build/main.pdf is ignored by git, so a push will not include it. Attach it to the release'
    fi
    if [[ paper/main.tex -nt paper/build/main.pdf ]]; then
        warn 'paper/main.tex is newer than main.pdf. Build the paper again'
    else
        pass 'main.pdf is not older than main.tex'
    fi
fi

section 'Git state'
changed=$(git status --porcelain --untracked-files=no)
untracked=$(git ls-files --others --exclude-standard)
report warn 'Tracked files with uncommitted changes' "$changed"
if [[ -n $untracked ]]; then
    warn "Untracked files that are not ignored: $(printf '%s\n' "$untracked" | wc -l), by top-level path:"
    detail "$(printf '%s\n' "$untracked" | awk -F/ '{n[$1]++} END {for (k in n) print n[k], k}' | sort -k2)"
else
    pass 'Untracked files that are not ignored: none'
fi

section 'Release files in dist'
if [[ -f dist/SHA256SUMS ]]; then
    if bad=$(cd dist && sha256sum --check --quiet SHA256SUMS 2>&1); then
        pass 'All checksums in dist/SHA256SUMS match'
    else
        fail 'dist/SHA256SUMS does not match the files'
        detail "$bad"
    fi
fi
if [[ -f dist/verification.txt ]]; then
    built=$(awk '/^Final commit / {print $3}' dist/verification.txt)
    head=$(git rev-parse HEAD)
    if [[ $built != "$head" ]]; then
        warn "dist is stale: built from ${built:0:12}, but HEAD is ${head:0:12}"
    elif [[ -n $changed ]]; then
        warn "dist was built from HEAD (${head:0:12}), but the working tree has changes since then"
    else
        pass "dist was built from HEAD (${head:0:12})"
    fi
else
    warn 'dist/verification.txt is missing, so the age of dist is unknown'
fi
if [[ -f scripts/verify-release.sh ]]; then
    if out=$(bash scripts/verify-release.sh 2>&1); then
        pass 'scripts/verify-release.sh succeeds'
    else
        warn 'scripts/verify-release.sh fails. Build dist again from the commit to be released'
        if [[ -n $out ]]; then detail "$out"; fi
    fi
fi

section 'Private data in files to be published'
report fail 'Paths in a home directory' "$(search '(/home/|/Users/|[A-Za-z]:\\Users\\)[A-Za-z0-9_]')"
report warn 'Paths in /tmp' "$(search '/tmp/[A-Za-z0-9_]')"

names=$({
    hostname
    printf '%s\n' ${PRIVATE_NAMES:-}
    if [[ -r $HOME/.ssh/config ]]; then
        awk 'tolower($1) == "host" {for (i = 2; i <= NF; i++) print $i}' "$HOME/.ssh/config"
    fi
} 2>/dev/null | grep -vE '[*?!]|^(localhost|github\.com|gitlab\.com|bitbucket\.org)$' | grep -E '.{4,}' | sort -u)
if [[ -n $names ]]; then
    report fail "Machine names ($(printf '%s\n' "$names" | wc -l) checked)" \
        "$(files | xargs -0 -r grep -nIHiwF -e "$names" -- 2>/dev/null)"
else
    warn 'Machine names: no names known, nothing checked'
fi

secrets='-----BEGIN [A-Z ]*PRIVATE KEY-----'
secrets+='|(^|[^A-Za-z0-9])(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|glpat-[A-Za-z0-9_-]{20,})'
secrets+='|(^|[^A-Za-z0-9])(sk-[A-Za-z0-9_-]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{35}|npm_[A-Za-z0-9]{36}|pypi-[A-Za-z0-9_-]{30,})'
secrets+='|(password|passwd|secret|api_?key|access_?token|auth_?token)["'\'']?[[:space:]]*[:=][[:space:]]*["'\''][^"'\'' ]{8,}["'\'']'
report fail 'Possible keys, tokens or passwords' "$(search -i -o -e "$secrets" | cut -d: -f1,2 | sort -u)"
report fail 'Files that usually hold secrets' \
    "$(files | tr '\0' '\n' | grep -iE '(^|/)(\.env(\..+)?|\.netrc|\.npmrc|\.pypirc|id_(rsa|dsa|ecdsa|ed25519)|credentials(\.json)?|.+\.(pem|key|p12|pfx|kdbx))$')"
report warn 'E-mail addresses' "$(search -o '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}' | sort -u)"

section 'Large and binary files outside dist'
large=$(files | grep -zv '^dist/' | xargs -0 -r stat -c '%s %n' | awk '$1 > 1048576' | sort -rn)
report warn 'Files above 1 MiB' "$large"
binary=$(files | grep -zv '^dist/' | xargs -0 -r grep -LI '' -- 2>/dev/null | while IFS= read -r f; do
    if [[ -s $f ]]; then printf '%s\n' "$f"; fi
done)
report fail 'Binary files other than images, fonts and PDF' "$(printf '%s' "$binary" | grep -viE '\.(png|jpe?g|gif|webp|ico|pdf|woff2?|ttf|otf)$')"
report warn 'Tracked files in dist' "$(git ls-files dist)"

section 'Release files: private data'
report warn 'Files in dist that contain a home directory path' "$(grep -rlaE '(/home/|/Users/)[A-Za-z0-9_]' dist 2>/dev/null)"

section 'Git history (a push publishes all of it)'
log() { git log --format='%h %s' "$@" ; }
report warn 'Commits that add or remove a home directory path' "$(log -E -G '(/home/|/Users/)[A-Za-z0-9_]')"
report fail 'Commits that add or remove a possible key or token' "$(log -E -G "${secrets%|(password*}")"
report warn 'Author e-mail addresses that become public' "$(git log --format='%ae%n%ce' | sort -u | grep -v '@users\.noreply\.github\.com$')"

printf '\n%d PASS, %d WARN, %d FAIL\n' "$passes" "$warns" "$fails"
if ((fails > 0)); then
    echo 'Not ready to publish. Fix the FAIL lines first.'
    exit 1
fi
if ((warns > 0)); then echo 'No blockers. Read the WARN lines before you publish.'; else echo 'Ready to publish.'; fi
