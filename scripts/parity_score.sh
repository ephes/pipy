#!/usr/bin/env bash
# Reproducible 49-row parity-score check against docs/parity-criterion.md.
# Counts features that pass their per-row Verify command.
#
# Exit code 0 if score ≥ 40/49 AND ≥ 5 "big" features pass.
# Otherwise exit code 1; invalid explicit-interpreter configuration exits 2
# before any score row runs.

set -u

cd "$(dirname "$0")/.."

# The rows score the ordinary executor's Pi parity with the deterministic fake
# provider, which a durable session does not bind; since DE44h made durable
# sessions the default, keep the legacy executor unless the caller chose.
export PIPY_DURABLE_DEFAULT="${PIPY_DURABLE_DEFAULT:-0}"

# Test callers already own an installed environment. Never ask uv to resolve or
# synchronize that shared environment under their temporary HOME.
parity_run() {
    local target="$1"
    shift
    if [ "${PIPY_PARITY_PYTHON+x}" != x ]; then
        uv run "$target" "$@"
        return $?
    fi
    case "$target" in
        python) "$PIPY_PARITY_PYTHON" "$@" ;;
        pytest) "$PIPY_PARITY_PYTHON" -m pytest "$@" ;;
        pipy|pipy-session)
            "$PIPY_PARITY_PYTHON" "${PIPY_PARITY_PYTHON%/*}/$target" "$@" ;;
        *) return 2 ;;
    esac
}
export -f parity_run

configuration_error() {
    printf 'parity-score configuration error: %s\n' "$1" >&2
    exit 2
}

if [ "${PIPY_PARITY_PYTHON+x}" = x ]; then
    case "$PIPY_PARITY_PYTHON" in
        /*) ;;
        *) configuration_error 'PIPY_PARITY_PYTHON must be an absolute interpreter path' ;;
    esac
    [ -x "$PIPY_PARITY_PYTHON" ] || configuration_error 'selected Python is not executable'
    parity_run python -c 'import sys; raise SystemExit(sys.prefix == sys.base_prefix)' \
        >/dev/null 2>&1 || configuration_error 'selected Python must run in an installed virtual environment'
    parity_run pytest --version >/dev/null 2>&1 \
        || configuration_error 'selected Python cannot run pytest'
    for target in pipy pipy-session; do
        [ -f "${PIPY_PARITY_PYTHON%/*}/$target" ] \
            || configuration_error "installed $target console script is missing"
        parity_run "$target" --help >/dev/null 2>&1 \
            || configuration_error "installed $target console script cannot run"
    done
fi

PASS=0
FAIL=0
BIG_PASS=0

check() {
    local id="$1"
    local label="$2"
    local big="$3"
    local cmd="$4"
    if bash -c "$cmd" > /dev/null 2>&1; then
        printf "  ✅  %-4s  %s\n" "$id" "$label"
        PASS=$((PASS + 1))
        if [ "$big" = "big" ]; then
            BIG_PASS=$((BIG_PASS + 1))
        fi
    else
        printf "  ❌  %-4s  %s\n" "$id" "$label"
        FAIL=$((FAIL + 1))
    fi
}

echo "── Providers (A1–A11) ──────────────────────────────"
check A1  "faux/fake"                small  "test -f src/pipy_harness/native/fake.py"
check A2  "openai-responses"         small  "test -f src/pipy_harness/native/providers/openai_responses.py"
check A3  "openai-codex-responses"   small  "test -f src/pipy_harness/native/openai_codex_provider.py"
check A4  "openai-completions"       small  "test -f src/pipy_harness/native/providers/openai_completions.py"
check A5  "anthropic"                big    "test -f src/pipy_harness/native/providers/anthropic_messages.py"
check A6  "google (Gemini)"          big    "test -f src/pipy_harness/native/providers/google_generative_ai.py"
check A7  "google-vertex"            small  "test -f src/pipy_harness/native/providers/google_vertex.py"
check A8  "mistral"                  big    "test -f src/pipy_harness/native/providers/mistral.py"
check A9  "amazon-bedrock"           big    "test -f src/pipy_harness/native/providers/bedrock.py"
check A10 "azure-openai"             small  "test -f src/pipy_harness/native/providers/azure_openai_responses.py"
check A11 "cloudflare"               small  "test -f src/pipy_harness/native/providers/cloudflare.py"

echo
echo "── Agent tools + output bounding (B1–B9) ───────────"
check B1  "read"        small  "test -f src/pipy_harness/native/tools/read.py"
check B2  "ls"          small  "test -f src/pipy_harness/native/tools/ls.py"
check B3  "grep"        small  "test -f src/pipy_harness/native/tools/grep.py"
check B4  "find"        small  "test -f src/pipy_harness/native/tools/find.py"
check B5  "write"       small  "test -f src/pipy_harness/native/tools/write.py"
check B6  "edit"        small  "test -f src/pipy_harness/native/tools/edit.py"
# B7 is a behavior check, not a registration rubber-stamp: it resolves the
# bash tool from the production registry and proves runtime containment —
# a safe command runs, `.git` access through a direct path is refused (no
# shell metacharacters, so containment happens at resolution time), and
# command substitution is refused. A dormant unregistered helper cannot pass.
check B7  "bash"        big    "parity_run python scripts/parity_checks/bash_behavior.py"
# Preserve the historical 49-row denominator while turning the former
# edit-diff row into the durable parity criterion: the production registry,
# provider schema names, prompt inventory, and extension reservations must all
# expose exactly Pi's seven tools in provider-visible order.
check B8  "7-tool manifest" small  "parity_run pytest -q tests/test_native_coding_session.py::test_production_tool_inventories_match_exact_pi_manifest"
# Pi keeps output truncation internal rather than advertising another agent
# tool. Exercise pipy's independent read, bash, and provider-visible result
# bounds instead of checking for a model-facing helper module.
check B9  "output bounds" small  "parity_run pytest -q tests/test_native_tools_read.py::test_read_tool_byte_truncation_notice tests/test_bash_tool.py::test_bounds_large_output tests/test_native_tools_base.py::test_tool_execution_result_rejects_oversized_output"

echo
echo "── Core subsystems (C1–C15) ────────────────────────"
check C1  "CLI entry"                small  "parity_run pipy --help 2>&1 | grep -q 'pipy'"
check C2  "run mode"                 small  "parity_run pipy run --help 2>&1 | grep -q goal"
check C3  "REPL mode"                small  "parity_run pipy repl --help 2>&1 | grep -q repl"
check C4  "Session persistence"      small  "parity_run pipy-session list --help 2>&1 | grep -q list"
check C5  "Session catalog"          small  "parity_run pipy-session search --help 2>&1 | grep -q search"
check C6  "Provider port"            small  "test -f src/pipy_harness/native/provider.py"
check C7  "Tool port + registry"     small  "grep -q 'class AgentToolCapabilities' src/pipy_harness/native/agent/tools.py && grep -q 'class NativeToolCapabilities' src/pipy_harness/native/tool_capabilities.py && grep -q production_tool_registry src/pipy_harness/native/coding/session.py"
check C8  "Workspace context"        small  "test -f src/pipy_harness/native/workspace_context.py"
check C9  "System prompt"            small  "grep -q system_prompt src/pipy_harness/native/workspace_context.py"
check C10 "Tool budget"              small  "grep -q tool_budget src/pipy_harness/native/coding/session.py"
# C11: the model-driven file tools follow Pi with no deny list (READ2,
# READ2b); the default-deny remains in the allowlisted command sandbox.
check C11 ".git default-deny"        small  "grep -q _is_ignored_or_generated src/pipy_harness/native/command_sandbox.py"
# C12 (transcript sidecar) was retired with the no-tool REPL: the native
# session tree IS the full transcript, so the opt-in `transcripts.py` sidecar
# no longer exists. The row is intentionally dropped from the rubric.
check C13 "JSON output mode"         small  "parity_run pipy repl --help 2>&1 | grep -q -- '--mode'"
check C14 "Streaming output"         big    "grep -q StreamChunkSink src/pipy_harness/native/provider.py && grep -q -- '--stream' src/pipy_harness/cli.py"
check C15 "Retry/backoff"            big    "test -f src/pipy_harness/native/retry.py"

echo
echo "── Workspace context + resource loading (D1–D8) ────"
check D1 "Parent-walk"               small  "grep -q parent src/pipy_harness/native/workspace_context.py"
check D2 "Byte caps"                 small  "grep -q byte_cap src/pipy_harness/native/workspace_context.py"
check D3 "PIPY_CONFIG_HOME"          small  "grep -q PIPY_CONFIG_HOME src/pipy_harness/native/workspace_context.py"
# D4/D5/D6 are behavior checks, not file-existence rubber-stamps: each asserts
# the resource dispatcher is wired into the product tool-loop REPL AND that it
# resolves a seeded workspace resource to a bounded provider turn. Recreating a
# dormant helper module cannot satisfy them. (The no-tool REPL was retired; the
# product coding session now reaches the dispatcher through repl/collaborators.py.)
check D4 "Skills loading"            small  "grep -q dispatch_resource_command src/pipy_harness/native/repl/collaborators.py && parity_run python -c \"import tempfile,pathlib; from pipy_harness.native.resources import WorkspaceResources,dispatch_resource_command,DISPATCH_SKILL_RUN as K; d=pathlib.Path(tempfile.mkdtemp()); p=d/'.pipy'/'skills'; p.mkdir(parents=True); _=(p/'demo.md').write_text(chr(10).join(['---','name: demo','description: demo skill','---','SKILLBODY',''])); r=WorkspaceResources.discover(d,config_home_env={},home_dir=d,include_workspace_defaults=True); x=dispatch_resource_command('/skill:demo',r); raise SystemExit(0 if x and x.kind==K and x.provider_text and 'SKILLBODY' in x.provider_text else 1)\""
check D5 "Prompt templates"          small  "grep -q dispatch_resource_command src/pipy_harness/native/repl/collaborators.py && parity_run python -c \"import tempfile,pathlib; from pipy_harness.native.resources import WorkspaceResources,dispatch_resource_command,DISPATCH_TEMPLATE_RUN as K; d=pathlib.Path(tempfile.mkdtemp()); p=d/'.pipy'/'templates'; p.mkdir(parents=True); _=(p/'rev.md').write_text(chr(10).join(['---','name: rev','---','review ARGS='+chr(36)+'ARGUMENTS',''])); r=WorkspaceResources.discover(d,config_home_env={},home_dir=d,include_workspace_defaults=True); x=dispatch_resource_command('/rev hello',r); raise SystemExit(0 if x and x.kind==K and x.provider_text and 'ARGS=hello' in x.provider_text else 1)\""
check D6 "Custom slash commands"     small  "grep -q dispatch_resource_command src/pipy_harness/native/repl/collaborators.py && parity_run python -c \"import tempfile,pathlib; from pipy_harness.native.resources import WorkspaceResources,dispatch_resource_command,DISPATCH_COMMAND_RUN as K; d=pathlib.Path(tempfile.mkdtemp()); p=d/'.pipy'/'commands'; p.mkdir(parents=True); _=(p/'dep.md').write_text(chr(10).join(['---','name: dep','---','deploy '+chr(36)+'ARGUMENTS',''])); r=WorkspaceResources.discover(d,config_home_env={},home_dir=d,include_workspace_defaults=True); x=dispatch_resource_command('/dep prod',r); raise SystemExit(0 if x and x.kind==K and x.provider_text and 'deploy prod' in x.provider_text else 1)\""
# D7 is a behavior check, not a file-existence rubber-stamp: it applies a theme
# via select_theme (the function the /settings theme picker calls) and proves the
# selected theme changes the rendered chrome styling (default pi separator, ocean
# separator after switching), while NO_COLOR / non-TTY always force plain output
# regardless of the selected theme. Theme selection lives in the /settings dialog
# (the open_theme_selector picker); the pipy-only /theme command was removed.
check D7 "Themes"                    small  "grep -q 'def select_theme' src/pipy_harness/native/themes.py && grep -q 'def open_theme_selector' src/pipy_harness/native/repl/settings_actions.py && parity_run python scripts/parity_checks/theme_behavior.py"
# D8 is a behavior check, not a grep rubber-stamp: it seeds a workspace PNG,
# drives the product tool-loop REPL with a real @image: prompt, and proves
# the image reaches the provider as a bounded, type-validated attachment that a
# multimodal adapter renders as a native image block, that a non-image binary
# fails closed, and that the metadata-first result records only safe counters —
# never the raw base64 image data.
check D8 "Image attachments"         small  "grep -q 'def resolve_image_attachments' src/pipy_harness/native/image_attachment.py && grep -q 'attachments=' src/pipy_harness/native/repl/loop_step.py && parity_run python scripts/parity_checks/attachment_behavior.py"

echo
echo "── Advanced session features (E1–E7) ───────────────"
check E1 "Session resume"            big    "test -f src/pipy_harness/native/session_resume.py || grep -rq --include='*.py' 'def resume' src/pipy_harness/native/ 2>/dev/null"
# E2/E3 are behavior checks, not file-existence rubber-stamps: each runs a
# helper that seeds a temporary session record and proves the live behavior.
# E2 proves /compact reduces the provider-visible context (recorded
# native.session.compacted counters) AND that tool-loop compaction preserves
# provider message-protocol validity (no orphaned tool result). E3 proves a
# branch child records safe parent/branch/fork metadata, emits
# native.session.resumed, and leaves the parent record byte-for-byte immutable.
check E2 "Session compaction"        big    "grep -q compact_agent_history src/pipy_harness/native/repl/loop_step.py && parity_run python scripts/parity_checks/compaction_behavior.py"
check E3 "Session branching"         small  "grep -q build_session_lineage src/pipy_harness/native/session_resume.py && parity_run python scripts/parity_checks/branching_behavior.py"
check E4 "Session export"            small  "test -f src/pipy_session/export.py || parity_run pipy-session export --help 2>&1 | grep -q export"
# E5 is a behavior check, not a file/grep rubber-stamp: it drives the product
# tool-loop REPL through the shared NativeReplProviderState boundary and proves
# a mid-session /model switch rebinds the live provider/model in subsequent
# turns, that the availability gate refuses an unavailable target (prior
# selection preserved), that the path clears the provider-visible conversation
# on a successful switch and preserves it on a refused one, and that /model
# itself creates no provider/tool/archive side effects.
check E5 "Dynamic provider swap"     big    "parity_run python scripts/parity_checks/dynamic_provider_behavior.py"
check E6 "Settings panel"            small  "grep -q '/settings' src/pipy_harness/native/repl/wiring.py"
check E7 "RPC / SDK"                 small  "test -f src/pipy_harness/rpc.py || test -f src/pipy_harness/sdk.py"

echo
echo "─────────────────────────────────────────────────────"
TOTAL=$((PASS + FAIL))
printf "Score: %d / %d  (big features passed: %d)\n" "$PASS" "$TOTAL" "$BIG_PASS"

REQUIRED_PASS=40
REQUIRED_BIG=5
if [ "$PASS" -ge "$REQUIRED_PASS" ] && [ "$BIG_PASS" -ge "$REQUIRED_BIG" ]; then
    echo "Status: ✅ PASS (≥$REQUIRED_PASS features AND ≥$REQUIRED_BIG big features)"
    exit 0
else
    echo "Status: ❌ INCOMPLETE (need ≥$REQUIRED_PASS features and ≥$REQUIRED_BIG big features)"
    exit 1
fi
