# Source this file from interactive Bash to enable ??.
[[ $- == *i* && -z ${_ducky_loaded-} ]] || return 0

if [[ -n $(trap -p DEBUG) ]]; then
    printf 'ducky: an existing DEBUG trap prevents command capture.\n' >&2
    return 1
fi

_ducky_loaded=1
_ducky_script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
_ducky_python_script=$_ducky_script_dir/ducky.py
if [[ $OSTYPE == msys ]]; then
    # Convert only the script path. Git Bash must pass the failed command verbatim.
    _ducky_python_script=$(cygpath -m -- "$_ducky_python_script")
fi

_ducky_start() {
    [[ ${_ducky_ready-} == 1 ]] || return 0
    [[ $1 != '_ducky_finish "$?"' ]] || return 0
    [[ ${FUNCNAME[1]-} != _ducky_finish ]] || return 0
    _ducky_ready=0
    _ducky_restore_trace
    [[ $1 != _ducky_explain && $1 != '_ducky_explain '* ]] || return 0
    [[ -n ${_ducky_capture-} ]] || return 0

    local entry
    entry=$(HISTTIMEFORMAT= builtin history 1)
    _ducky_command=$1
    # History gives us the whole line, including pipelines and command lists.
    if [[ $entry =~ ^[[:blank:]]*([0-9]+)[*\ ]\ (.*)$ &&
        ${BASH_REMATCH[1]} != "${_ducky_history_number-}" ]]; then
        _ducky_command=${BASH_REMATCH[2]}
    fi

    exec 2>&"$_ducky_capture_fd"
    return 0
}

_ducky_restore_trace() {
    if [[ ${_ducky_added_trace-} == 1 ]]; then
        set +T
        unset _ducky_added_trace
    fi
}

_ducky_finish() {
    local status=$1 waiting=${_ducky_ready-}
    _ducky_ready=0
    _ducky_restore_trace
    if [[ -n ${_ducky_capture-} ]]; then
        exec 2>&"$_ducky_stderr_fd" {_ducky_stderr_fd}>&- {_ducky_capture_fd}>&-
        # A background job can keep the pipe open after Bash returns to the prompt.
        local attempt
        for attempt in {1..10}; do
            kill -0 "$_ducky_tee_pid" 2>/dev/null || break
            sleep 0.01
        done
        if (( status != 0 )) && [[ $waiting == 1 ]]; then
            local entry
            entry=$(HISTTIMEFORMAT= builtin history 1)
            if [[ $entry =~ ^[[:blank:]]*([0-9]+)[*\ ]\ (.*)$ &&
                ${BASH_REMATCH[1]} != "${_ducky_history_number-}" ]]; then
                _ducky_command=${BASH_REMATCH[2]}
                # A parse error has no DEBUG event. Reproduce its diagnostic
                # with Bash's syntax-only mode, which never runs the input.
                if (( status == 2 )) && [[ ! -s $_ducky_capture ]]; then
                    local -a parser_options=()
                    if shopt -q extglob; then
                        parser_options=(-O extglob)
                    fi
                    BASH_ENV= "$BASH" --noprofile --norc "${parser_options[@]}" -n \
                        <<< "$_ducky_command" 2> "$_ducky_capture" || :
                fi
            fi
        fi
        if (( status != 0 )) && [[ -n ${_ducky_command-} ]]; then
            _ducky_failed_command=$_ducky_command
            _ducky_failed_status=$status
            _ducky_failed_stderr=$(cat -- "$_ducky_capture"; printf '.')
            _ducky_failed_stderr=${_ducky_failed_stderr%.}
        fi
        rm -f -- "$_ducky_capture"
        unset _ducky_capture _ducky_command
    fi
    return "$status"
}

_ducky_arm() {
    local entry
    entry=$(HISTTIMEFORMAT= builtin history 1)
    if [[ $entry =~ ^[[:blank:]]*([0-9]+) ]]; then
        _ducky_history_number=${BASH_REMATCH[1]}
    fi
    _ducky_capture=$(mktemp) || return 0
    exec {_ducky_stderr_fd}>&2
    # Start tee before Bash opens any pipes belonging to the next command.
    exec {_ducky_capture_fd}> >(tee -- "$_ducky_capture" >&"$_ducky_stderr_fd")
    _ducky_tee_pid=$!
    # Let a bare subshell inherit DEBUG until its first command starts.
    if [[ $- != *T* ]]; then
        _ducky_added_trace=1
        set -T
    fi
    _ducky_ready=1
}

_ducky_explain() {
    if (( $# > 1 )) || [[ $# == 1 && $1 != --show ]]; then
        printf 'Usage: ?? [--show]\n' >&2
        return 2
    fi
    if [[ -z ${_ducky_failed_status-} ]]; then
        printf 'ducky: no failed command captured in this shell yet.\n'
        return 0
    fi
    if [[ ${1-} == --show ]]; then
        printf 'Command: %s\nExit status: %s\nstderr:\n' "$_ducky_failed_command" "$_ducky_failed_status"
        printf '%s' "${_ducky_failed_stderr:-(empty)}"
        [[ $_ducky_failed_stderr == *$'\n' ]] || printf '\n'
        return 0
    fi

    printf '%s' "$_ducky_failed_stderr" |
        MSYS2_ARG_CONV_EXCL='*' python -X utf8 "$_ducky_python_script" -- "$_ducky_failed_command" "$_ducky_failed_status"
}

_ducky_cleanup() {
    if [[ -n ${_ducky_capture-} ]]; then
        rm -f -- "$_ducky_capture"
    fi
    return "$1"
}

_ducky_install_exit_hook() {
    # Bash quotes the existing trap body in its reusable `trap -p` output.
    local previous
    previous=$(trap -p EXIT)
    if [[ -n $previous ]]; then
        eval "set -- ${previous#trap -- }"
    fi
    trap '_ducky_cleanup "$?"'"${1:+; $1}" EXIT
}

alias '??=_ducky_explain'
if [[ $(declare -p PROMPT_COMMAND 2>/dev/null) == 'declare -a '* ]]; then
    PROMPT_COMMAND=('_ducky_finish "$?"' "${PROMPT_COMMAND[@]}" '_ducky_arm')
else
    PROMPT_COMMAND=('_ducky_finish "$?"' "${PROMPT_COMMAND-}" '_ducky_arm')
fi
_ducky_install_exit_hook
trap '_ducky_start "$BASH_COMMAND"' DEBUG
