Test-only plugin distribution for `clouisle-harness`.

It is installed by the CLI test suite, never by the core package. It proves
that configured entry points are the only ones loaded, that a plugin's factory
output is validated per group, and that the CLI can complete an offline run
and resume a waiting call.
