# homeaway-managed-completion
# Bash completion for the installed HomeAway CLI; no external dependencies.
_homeaway_complete() {
  local candidate
  local -a words
  COMPREPLY=()
  words=("${COMP_WORDS[@]:1:COMP_CWORD}")
  # Bash may leave the new word implicit after a space or '='.
  if (( ${#words[@]} < COMP_CWORD )); then
    words+=("")
  fi
  while IFS= read -r candidate; do
    [[ -n "$candidate" ]] && COMPREPLY+=("$candidate")
  done < <(command homeaway --_complete "${words[@]}" 2>/dev/null)
}
complete -F _homeaway_complete homeaway
