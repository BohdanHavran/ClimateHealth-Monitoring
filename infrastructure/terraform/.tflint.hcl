# Built-in ruleset only: no plugin download and no version pin to maintain.
# Run from this directory: tflint --init && tflint --recursive
config {
  call_module_type = "local"
}

plugin "terraform" {
  enabled = true
  preset  = "recommended"
}
