#!/bin/bash
# tests/validate.sh
# vim: set tabstop=4 shiftwidth=4 expandtab:

# Local gate: run before committing. It needs no cloud or Vault access.
#
#   - Python unit tests
#   - bash -n on every shell script, and shellcheck when it is installed
#   - ansible-playbook --syntax-check on the playbooks, when it is installed
#   - terraform fmt -check on the provider roots
#   - terraform validate on a scratch copy of each root, initialized with
#     -backend=false so the real roots and their state are never touched
#
# validate downloads the providers pinned in each .terraform.lock.hcl on first
# use. They are cached in $TF_PLUGIN_CACHE_DIR (default
# ~/.cache/dib7-deploy/terraform-plugins). Offline init requires a filesystem
# mirror configured via TF_CLI_CONFIG_FILE, as shown in README.md. Set
# SKIP_TERRAFORM_VALIDATE=1 to skip init and validate when no mirror is available.
# PYTHON_BIN and TERRAFORM_BIN choose the interpreters (default python3 and
# terraform).

set -u

repo_dir="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." > /dev/null && pwd -P)"
cd "$repo_dir" || exit 1

python_bin="${PYTHON_BIN:-python3}"
terraform_bin="${TERRAFORM_BIN:-terraform}"
failures=0

fail() {
    echo "  FAIL $*" >&2
    failures=$((failures + 1))
}

echo "== unit tests =="
if PYTHONDONTWRITEBYTECODE=1 "$python_bin" -m unittest discover -s tests ; then
    echo "  ok   unit tests"
else
    fail "unit tests"
fi

echo "== shell syntax =="
while IFS= read -r script ; do
    if bash -n "$script" ; then
        echo "  ok   $script"
    else
        fail "$script failed bash -n"
    fi
done < <(git ls-files '*.sh')

echo "== shellcheck =="
if command -v shellcheck > /dev/null 2>&1 ; then
    # SC1007 flags "CDPATH= cd", which is deliberate.
    if git ls-files -z '*.sh' | xargs -0 shellcheck -S warning --exclude=SC1007 ; then
        echo "  ok   shellcheck"
    else
        fail "shellcheck reported warnings"
    fi
else
    echo "  skip shellcheck (not installed)"
fi

echo "== ansible syntax =="
if command -v ansible-playbook > /dev/null 2>&1 ; then
    for playbook in playbooks/*.yml ; do
        if ansible-playbook -i localhost, --syntax-check "$playbook" > /dev/null ; then
            echo "  ok   $playbook"
        else
            fail "$playbook failed ansible-playbook --syntax-check"
        fi
    done
else
    echo "  skip ansible syntax (ansible-playbook not installed)"
fi

echo "== terraform fmt =="
if ! command -v "$terraform_bin" > /dev/null 2>&1 ; then
    fail "$terraform_bin not found; set TERRAFORM_BIN"
elif "$terraform_bin" fmt -check -recursive environments ; then
    echo "  ok   environments"
else
    fail "terraform fmt -check (run: $terraform_bin fmt -recursive environments)"
fi

echo "== terraform validate =="
if [ "${SKIP_TERRAFORM_VALIDATE:-0}" = 1 ] ; then
    echo "  skip SKIP_TERRAFORM_VALIDATE=1"
elif command -v "$terraform_bin" > /dev/null 2>&1 ; then
    export TF_PLUGIN_CACHE_DIR="${TF_PLUGIN_CACHE_DIR:-$HOME/.cache/dib7-deploy/terraform-plugins}"
    mkdir -p -- "$TF_PLUGIN_CACHE_DIR"
    scratch="$(mktemp -d)"
    trap 'rm -rf -- "$scratch"' EXIT
    for root in environments/*/ ; do
        name="$(basename -- "$root")"
        cp -R -- "$root" "$scratch/$name"
        # Drop any local working data so the copy initializes from the lock file.
        rm -rf -- "$scratch/$name/.terraform"
        if ! "$terraform_bin" -chdir="$scratch/$name" init -backend=false -input=false \
                -lockfile=readonly -no-color > "$scratch/$name.init.log" 2>&1 ; then
            tail -n 5 -- "$scratch/$name.init.log" >&2
            fail "$name: terraform init (check the lock file, registry access, or configured mirror)"
        elif "$terraform_bin" -chdir="$scratch/$name" validate -no-color > "$scratch/$name.log" 2>&1 ; then
            echo "  ok   $name"
        else
            cat -- "$scratch/$name.log" >&2
            fail "$name: terraform validate"
        fi
    done
fi

if [ "$failures" -ne 0 ] ; then
    echo "Validation failed: $failures check(s)." >&2
    exit 1
fi
echo "Validation passed."
