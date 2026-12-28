#!/bin/bash
# Prepare a local review snapshot from the public repository. Never publish it.
set -euo pipefail
umask 077
die() { printf '%s\n' "$*" >&2; exit 1; }
ref=HEAD
target=
legacy=false
while (($#)); do
    case "$1" in
        --ref) ref=$2; shift 2 ;;
        --target) target=$2; shift 2 ;;
        --include-historical-releases) legacy=true; shift ;;
        *) die "usage: export-public.sh --target NEW_PATH [--ref COMMIT] [--include-historical-releases]" ;;
    esac
done
[[ -n $target && ! -e $target && ! -L $target ]] || die "supply a new target directory"
target=$(realpath -m -- "$target")
parent=$(dirname -- "$target")
mkdir -p -- "$parent"
cd "$(git rev-parse --show-toplevel)"
commit=$(git rev-parse --verify --end-of-options "$ref^{commit}")
tmp=$(mktemp -d "$parent/.zf-export.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
out=$tmp/review
mkdir "$out"
allowed=(AGENTS.md CLAUDE.md zf.yaml feishu.yaml README.md README.zh-CN.md
    CHANGELOG.md LICENSE DISCLAIMER.md install.sh assets/readme .python-version .env.example
    pyproject.toml uv.lock src web examples tests tools scripts skills yoke channel_roles
    .claude/rules .claude/commands/audit-backlogs.md .claude/skills .codex/skills docs/manual)
if $legacy; then allowed+=(docs/releases); fi
paths=()
for path in "${allowed[@]}"; do
    if git cat-file -e "$commit:$path" 2>/dev/null; then paths+=("$path"); fi
done
(( ${#paths[@]} )) || die "no public paths in this revision"
git ls-tree -r "$commit" -- "${paths[@]}" > "$tmp/entries"
if grep -Eq '^(120000|160000) ' "$tmp/entries"; then die "review links and submodules before export"; fi
paths+=(':(exclude,glob)**/artifacts/**' ':(exclude,glob)**/skills/cangjie-*/**'
    ':(exclude,glob)**/yoke/cangjie-*/**'
    ':(exclude,glob)**/.env' ':(exclude,glob)**/.env.local' ':(exclude,glob)**/.zf/**')
git archive --format=tar "$commit" -- "${paths[@]}" | tar -xf - -C "$out"
if [[ -f $out/feishu.yaml ]]; then
    # Strip environment defaults. Reject inline secrets including quoted keys.
    perl -pe '
        s/\$\{([A-Z_][A-Z_0-9]*):-[^{}]*\}/\${$1}/g;
        next if /^\s*#/;
        if (/(?:^|[\s,{])["\x27]?(?:app_id|app_secret|verification_token|encrypt_key|action_token_secret)["\x27]?\s*:\s*(.*)$/i) {
            die "literal Feishu credential field exported\n"
                unless $1 =~ /^["\x27]?\$\{[A-Z_][A-Z_0-9]*\}["\x27]?\s*(?:#.*)?$/;
        }
        die "literal Feishu identity exported\n" if /(?:^|[\s"\x27])(?:ou|oc|cli)_[A-Za-z0-9_]+/;
    ' "$out/feishu.yaml" > "$tmp/config"
    cat "$tmp/config" > "$out/feishu.yaml"
fi
pattern=${ZF_EXPORT_PRIVATE_RG_PATTERN:-'^[[:space:]]*-----BEGIN ([A-Z0-9]+ )?PRIVATE KEY-----'}
scan=(grep -rlE)
if command -v rg >/dev/null; then scan=(rg --hidden --no-ignore -l); fi
if "${scan[@]}" -- "$pattern" "$out" > "$tmp/matches"; then
    die "private sanitization scan matched, review the source revision"
else
    [[ $? == 1 ]] || die "private sanitization scan failed"
fi
# Publish only after every check, on the same filesystem and to a new path.
perl -e 'mkdir($ARGV[1],0700) or die $!; rename($ARGV[0],$ARGV[1]) or die $!' "$out" "$target"
