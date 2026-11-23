# Shared by check-token-leak.sh and its test. Source it, do not run it.
#
# token_patterns TOKEN prints one fixed-string search pattern per line: the token, and the middle of its base64 form at the
# three byte alignments it can have inside a larger payload. The first and last 4 characters of each encoding depend on the
# neighbouring bytes (or padding), so they are dropped and what is left is the same whatever surrounds the token.
token_patterns() {
  local t="$1" pad="" k b
  printf '%s\n' "$t"
  for k in 0 1 2; do
    b="$(printf '%s%s' "$pad" "$t" | base64 -w0)"
    printf '%s\n' "${b:4:${#b}-8}"
    pad+="x"
  done
}
