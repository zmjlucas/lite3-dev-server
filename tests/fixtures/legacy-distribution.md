# Previous SDK distribution fixture

The upgrade check uses `lite3_dev_server-0.12.0-py3-none-any.whl`.
It installs the oldest supported SDK, upgrades the distribution by name,
and checks the installed SDK and tools.

The wheel was built from a Git archive of commit
`f46cfdae189a2cb18e83dd839db7312de2da2734` with
`python -m build --wheel --no-isolation` and the commit time as
`SOURCE_DATE_EPOCH`. Its embedded source revision is unknown.

SHA-256 `8c4ff645b1d923317c5c9f950d15b0b68a7fd59cdf1f68b4a36951e8185c3ae3`
